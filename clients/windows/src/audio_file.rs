//! `--live-audio FILE`: a WAV file stands in for the microphone in a
//! command-line Live run, so a Live test can run without anyone speaking.
//! The file must be PCM16 mono at [`MIC_RATE`] (what the microphone sends).
//! It plays in real time, in [`CHUNK_BYTES`] pieces, and then silence goes
//! on until the run ends, so the Live model hears each request end.

use std::time::{Duration, Instant};

use freefall_client_core::runner::MicRead;

use crate::tray::{CHUNK_BYTES, MIC_RATE};

/// The PCM16 samples of a WAV file, if it is PCM16 mono at [`MIC_RATE`].
pub fn pcm_of_wav(bytes: &[u8]) -> Result<Vec<u8>, String> {
    if bytes.len() < 12 || &bytes[0..4] != b"RIFF" || &bytes[8..12] != b"WAVE" {
        return Err("not a WAV file".into());
    }
    let mut at = 12;
    let mut format_ok = None;
    while at + 8 <= bytes.len() {
        let id = &bytes[at..at + 4];
        let size = u32::from_le_bytes(bytes[at + 4..at + 8].try_into().unwrap()) as usize;
        let body = at + 8;
        let end = body
            .checked_add(size)
            .filter(|e| *e <= bytes.len())
            .ok_or("a WAV chunk runs past the end")?;
        match id {
            b"fmt " if size >= 16 => {
                let f = &bytes[body..end];
                let tag = u16::from_le_bytes([f[0], f[1]]);
                let channels = u16::from_le_bytes([f[2], f[3]]);
                let rate = u32::from_le_bytes(f[4..8].try_into().unwrap());
                let bits = u16::from_le_bytes([f[14], f[15]]);
                format_ok = Some(tag == 1 && channels == 1 && rate == MIC_RATE && bits == 16);
            }
            b"data" => {
                return match format_ok {
                    Some(true) => Ok(bytes[body..end].to_vec()),
                    Some(false) => Err(format!("the WAV file must be PCM16 mono at {MIC_RATE} Hz")),
                    None => Err("the WAV file has no format before its data".into()),
                };
            }
            _ => {}
        }
        at = end + (size & 1); // chunks are padded to an even size
    }
    Err("the WAV file has no data".into())
}

/// The microphone a WAV file plays: chunk n is due n x 40 ms after the
/// first read; before that, Waiting. After the file, silence.
pub struct FileMic {
    pcm: Vec<u8>,
    sent: usize,
    start: Option<Instant>,
}

impl FileMic {
    pub fn new(pcm: Vec<u8>) -> Self {
        FileMic {
            pcm,
            sent: 0,
            start: None,
        }
    }

    /// The read at `now` (a parameter, so tests need no clock).
    pub fn read_at(&mut self, now: Instant) -> MicRead {
        let start = *self.start.get_or_insert(now);
        let due = now.duration_since(start).as_micros() / chunk_time().as_micros();
        if (self.sent as u128) > due {
            return MicRead::Waiting;
        }
        let from = self.sent * CHUNK_BYTES;
        self.sent += 1;
        let mut chunk = vec![0u8; CHUNK_BYTES];
        if from < self.pcm.len() {
            let n = (self.pcm.len() - from).min(CHUNK_BYTES);
            chunk[..n].copy_from_slice(&self.pcm[from..from + n]);
        }
        MicRead::Chunk(chunk)
    }

    pub fn read(&mut self) -> MicRead {
        self.read_at(Instant::now())
    }
}

/// How long one chunk plays.
fn chunk_time() -> Duration {
    Duration::from_micros(CHUNK_BYTES as u64 * 1_000_000 / (MIC_RATE as u64 * 2))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn wav(rate: u32, channels: u16, bits: u16, data: &[u8]) -> Vec<u8> {
        let mut v = b"RIFF".to_vec();
        v.extend(((36 + data.len()) as u32).to_le_bytes());
        v.extend(b"WAVEfmt ");
        v.extend(16u32.to_le_bytes());
        v.extend(1u16.to_le_bytes());
        v.extend(channels.to_le_bytes());
        v.extend(rate.to_le_bytes());
        v.extend((rate * channels as u32 * bits as u32 / 8).to_le_bytes());
        v.extend((channels * bits / 8).to_le_bytes());
        v.extend(bits.to_le_bytes());
        v.extend(b"data");
        v.extend((data.len() as u32).to_le_bytes());
        v.extend(data);
        v
    }

    #[test]
    fn only_pcm16_mono_at_the_mic_rate_plays() {
        assert_eq!(
            pcm_of_wav(&wav(24_000, 1, 16, &[1, 2, 3, 4])).unwrap(),
            vec![1, 2, 3, 4]
        );
        assert!(pcm_of_wav(&wav(16_000, 1, 16, &[0; 4])).is_err());
        assert!(pcm_of_wav(&wav(24_000, 2, 16, &[0; 4])).is_err());
        assert!(pcm_of_wav(&wav(24_000, 1, 8, &[0; 4])).is_err());
        assert!(pcm_of_wav(b"not a wav file at all").is_err());
        let mut cut = wav(24_000, 1, 16, &[0; 8]);
        cut.truncate(cut.len() - 4);
        assert!(pcm_of_wav(&cut).is_err());
    }

    #[test]
    fn the_file_plays_in_real_time_then_silence() {
        let pcm: Vec<u8> = (0..CHUNK_BYTES + 10).map(|i| (i % 250 + 1) as u8).collect();
        let mut mic = FileMic::new(pcm.clone());
        let t0 = Instant::now();
        let MicRead::Chunk(first) = mic.read_at(t0) else {
            panic!("the first chunk is due at once")
        };
        assert_eq!(first, pcm[..CHUNK_BYTES]);
        assert!(matches!(mic.read_at(t0 + Duration::from_millis(20)), MicRead::Waiting));
        let MicRead::Chunk(second) = mic.read_at(t0 + Duration::from_millis(40)) else {
            panic!("due at 40 ms")
        };
        assert_eq!(second[..10], pcm[CHUNK_BYTES..]);
        assert!(second[10..].iter().all(|b| *b == 0), "padded with silence");
        let MicRead::Chunk(after) = mic.read_at(t0 + Duration::from_millis(80)) else {
            panic!("silence goes on")
        };
        assert!(after.iter().all(|b| *b == 0) && after.len() == CHUNK_BYTES);
    }
}
