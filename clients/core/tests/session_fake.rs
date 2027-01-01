//! A whole client session against a scripted brain in memory, with the fake
//! OS backends. Nothing on this machine is captured or touched.

use std::time::{Duration, Instant};

use glider_client_core::backend::{AxAction, Input, TextSpots};
use glider_client_core::fakes::{self, FakeHandles};
use glider_client_core::media;
use glider_client_core::plan::PlannedEvent;
use glider_client_core::privacy::{AxNode, CaptureScope, TargetBinding};
use glider_client_core::protocol::*;
use glider_client_core::safety::{ConfirmPolicy, Decision, UserEvent, UserEventKind};
use glider_client_core::transport::{Incoming, MemTransport, Transport, mem_pair};
use glider_client_core::{Client, ClientConfig};
use serde_json::{Value, json};

const APP: TargetBinding = TargetBinding {
    pid: 4242,
    start_time: 1,
};
const T: Duration = Duration::from_millis(200);

struct Brain(MemTransport);

impl Brain {
    fn say(&mut self, kind: &str, data: Value) {
        let env = json!({"type": kind, "id": "evt_b", "session": "s_1", "ts": 1.0, "data": data});
        self.0.send_text(env.to_string()).unwrap();
    }
    /// The next text event from the client (binary frames are returned as `media`).
    fn next(&mut self) -> (String, Value) {
        match self.0.recv(T).unwrap().expect("client sent nothing") {
            Incoming::Text(t) => {
                let v: Value = serde_json::from_str(&t).unwrap();
                (v["type"].as_str().unwrap().to_string(), v["data"].clone())
            }
            Incoming::Binary(b) => {
                let (kind, ts, seq, _) = media::decode(&b).unwrap();
                ("media".into(), json!({"kind": kind as u8, "ts": ts, "seq": seq}))
            }
            Incoming::Closed => panic!("closed"),
        }
    }
    fn expect(&mut self, kind: &str) -> Value {
        let (k, d) = self.next();
        assert_eq!(k, kind, "{d}");
        d
    }
    fn idle(&mut self) -> bool {
        self.0.recv(Duration::from_millis(20)).unwrap().is_none()
    }
}

fn session(mode: Mode, private: bool) -> (Client<MemTransport>, Brain, FakeHandles) {
    let (client_end, brain_end) = mem_pair();
    let (backends, handles) = fakes::backends(private.then_some(APP));
    let mut cfg = ClientConfig::new("glider-test/0.1");
    cfg.mode = mode;
    if private {
        cfg.scope = CaptureScope::Private {
            display: 1,
            binding: APP,
            name: "FixtureApp".into(),
        };
    }
    let mut brain = Brain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "glider/0.2"}));
    let mut c = Client::new(cfg, client_end, backends);
    c.start(Duration::from_secs(1)).unwrap();
    let create = brain.expect("session.create");
    assert_eq!(create["mode"], json!(mode.as_str()));
    assert!(create["capabilities"].as_array().unwrap().contains(&json!("ax.search")));
    (c, brain, handles)
}

fn command(brain: &mut Brain, c: &mut Client<MemTransport>, cmds: Value) -> Vec<Value> {
    brain.say("computer.commands", json!({ "cmds": cmds }));
    c.pump(T).unwrap();
    brain.expect("computer.command.results")["results"]
        .as_array()
        .unwrap()
        .clone()
}

fn button(title: &str, rect: [i64; 4], enabled: bool) -> AxNode {
    AxNode {
        role: "button".into(),
        title: Some(title.into()),
        enabled,
        owner: Some(APP),
        rect,
        ..Default::default()
    }
}

#[test]
fn frames_say_they_were_captured_after_the_inputs_before_them() {
    // The brain's settle counts a frame captured after a command's `at` as
    // showing that command, even when the frame beats the acknowledgement.
    let (mut c, mut brain, _h) = session(Mode::DryRun, false);
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    let first = brain.expect("media.frame.meta")["captured"].as_f64().unwrap();
    let r = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "c1", "line": "click 640 360", "frame_seq": 1, "mode": "dry-run"}]),
    );
    let at = r[0]["at"].as_f64().unwrap();
    assert!(first <= at);
    std::thread::sleep(Duration::from_millis(2));
    assert!(c.capture_once().unwrap());
    let ts = brain.expect("media")["ts"].as_f64().unwrap();
    let captured = brain.expect("media.frame.meta")["captured"].as_f64().unwrap();
    assert!(at < captured && captured <= ts, "{at} < {captured} <= {ts}");
}

#[test]
fn commands_inherit_the_batch_frame_unless_they_name_their_own() {
    let (mut c, mut brain, h) = session(Mode::DryRun, false);
    assert!(c.capture_once().unwrap());
    assert_eq!(brain.expect("media")["seq"], 1);
    brain.expect(ev::FRAME_META);
    let mut send = |batch| {
        brain.say(ev::COMMANDS, batch);
        c.pump(T).unwrap();
        brain.expect(ev::COMMAND_RESULTS)["results"].take()
    };

    let results = send(json!({"frame_seq": 1, "cmds": [
        {"cmd_id": "batch", "line": "click 10 20"},
        {"cmd_id": "legacy", "line": "click 10 20", "seq": 99},
        {"cmd_id": "own", "line": "click 10 20", "frame_seq": 0, "seq": 1}
    ]}));
    assert_eq!(results[0]["ok"], true, "{results}");
    assert_eq!(results[0]["observed"]["planned"][0], "mouse_move 10.5 20.5");
    assert_eq!(results[1]["ok"], true);
    assert_eq!(results[2]["error"], "no_frame_mapping");

    let results = send(json!({"frame_seq": 99, "cmds": [
        {"cmd_id": "override", "line": "click 10 20", "frame_seq": 1},
        {"cmd_id": "unavailable", "line": "click 10 20", "seq": 1}
    ]}));
    assert_eq!(results[0]["ok"], true);
    assert_eq!(results[1]["error"], "no_frame_mapping");

    let results = send(json!({"cmds": [
        {"cmd_id": "legacy", "line": "click 10 20", "seq": 1},
        {"cmd_id": "missing", "line": "click 10 20"}
    ]}));
    assert_eq!(results[0]["ok"], true);
    assert_eq!(results[1]["error"], "no_frame_mapping");
    assert!(h.posted.borrow().is_empty());
}

#[test]
fn full_screen_dry_run_plans_and_posts_nothing() {
    let (mut c, mut brain, h) = session(Mode::DryRun, false);
    assert!(c.capture_once().unwrap());
    assert_eq!(brain.expect("media")["seq"], json!(1));
    let meta = brain.expect("media.frame.meta");
    assert_eq!((meta["width"].clone(), meta.get("region")), (json!(1280), None));
    assert!(brain.idle(), "no element table without a bound target");
    let r = command(
        &mut brain,
        &mut c,
        json!([
            {"cmd_id": "c1", "line": "click 640 360", "frame_seq": 1, "mode": "dry-run"},
            {"cmd_id": "c2", "line": "type \"hello\"", "frame_seq": 1, "mode": "dry-run"},
            {"cmd_id": "c3", "line": "say \"hi\"", "frame_seq": 1, "mode": "dry-run"},
            {"cmd_id": "c4", "line": "click 640 360", "frame_seq": 99, "mode": "dry-run"},
            {"cmd_id": "c5", "line": "click 640 360", "frame_seq": 1, "mode": "drive"},
            {"cmd_id": "c6", "line": "press #1", "frame_seq": 1, "mode": "dry-run", "element": {"table": "t1", "n": 1}},
        ]),
    );
    assert_eq!(r[0]["observed"]["via"], json!("dry-run"));
    assert_eq!(
        r[0]["observed"]["planned"],
        json!(["mouse_move 640.5 360.5", "mouse_down left", "mouse_up left"])
    );
    assert_eq!(r[1]["observed"]["planned"], json!(["unicode 5 chars"]));
    assert_eq!(r[2]["observed"]["via"], json!("noop"));
    assert_eq!(r[3]["error"], json!("no_frame_mapping"));
    assert!(r[4]["error"].as_str().unwrap().starts_with("bad_command: mode drive"));
    assert_eq!(r[5]["error"], json!("no_target_app"));
    assert!(h.posted.borrow().is_empty(), "dry-run never posts");
    assert!(h.ax_reads.borrow().is_empty(), "no app is read without a target");
}

#[test]
fn the_pointer_hears_labels_and_where_each_action_lands() {
    use glider_client_core::session::PointerEvent;
    use std::cell::RefCell;
    use std::rc::Rc;
    let (mut c, mut brain, _) = session(Mode::DryRun, false);
    let seen = Rc::new(RefCell::new(Vec::new()));
    let sink = seen.clone();
    c.set_pointer(Box::new(move |e| sink.borrow_mut().push(e)));
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    brain.expect("media.frame.meta");
    brain.say("computer.label.updated", json!({"label": "Working"}));
    c.pump(T).unwrap();
    command(
        &mut brain,
        &mut c,
        json!([
            {"cmd_id": "c1", "line": "click 640 360", "frame_seq": 1, "mode": "dry-run"},
            {"cmd_id": "c2", "line": "type \"hello\"", "frame_seq": 1, "mode": "dry-run"},
            {"cmd_id": "c3", "line": "drag 10 10 300 200", "frame_seq": 1, "mode": "dry-run"},
        ]),
    );
    assert_eq!(
        *seen.borrow(),
        vec![
            PointerEvent::Label("Working".into()),
            // A dry run clicks nothing: no ripple.
            PointerEvent::Target {
                x: 640.5,
                y: 360.5,
                click: false
            },
            // Typing has no point; a drag ends where it drops.
            PointerEvent::Target {
                x: 300.5,
                y: 200.5,
                click: false
            },
        ]
    );
    // Guide's point and the v1 ink lines are shown, never posted, in any
    // mode; the brain's ink.draw goes by the newest frame.
    seen.borrow_mut().clear();
    let r = command(
        &mut brain,
        &mut c,
        json!([
            {"cmd_id": "g1", "line": "point 100 50 \"Here\"", "frame_seq": 1, "mode": "guide"},
            {"cmd_id": "g2", "line": "circle 100 100 20", "frame_seq": 1, "mode": "guide"},
            {"cmd_id": "g3", "line": "highlight 10 20 30 40", "frame_seq": 1, "mode": "guide"},
            {"cmd_id": "g4", "line": "arrow 0 0 99 49", "frame_seq": 1, "mode": "guide"},
            {"cmd_id": "g5", "line": "clear", "frame_seq": 1, "mode": "guide"},
        ]),
    );
    assert!(
        r.iter()
            .all(|r| r["ok"] == json!(true) && r["observed"]["via"] == json!("noop")),
        "{r:?}"
    );
    brain.say(
        "ink.draw",
        json!({"shape": "rect", "params": {"x": 10, "y": 10, "w": 40, "h": 20}, "color": "#4285ff", "ttl_ms": 1200}),
    );
    c.pump(T).unwrap();
    use glider_client_core::session::{Shape, ShapeKind};
    let shape = |kind| {
        PointerEvent::Shape(Shape {
            kind,
            colour: None,
            life: None,
        })
    };
    assert_eq!(
        *seen.borrow(),
        vec![
            PointerEvent::Point {
                x: 100.5,
                y: 50.5,
                label: Some("Here".into())
            },
            shape(ShapeKind::Ellipse {
                x: 80.5,
                y: 80.5,
                w: 40.0,
                h: 40.0
            }),
            shape(ShapeKind::Box {
                x: 10.0,
                y: 20.0,
                w: 30.0,
                h: 40.0
            }),
            shape(ShapeKind::Arrow {
                x1: 0.5,
                y1: 0.5,
                x2: 99.5,
                y2: 49.5
            }),
            PointerEvent::ClearShapes,
            PointerEvent::Shape(Shape {
                kind: ShapeKind::Box {
                    x: 10.0,
                    y: 10.0,
                    w: 40.0,
                    h: 20.0
                },
                colour: Some(0x4285FF),
                life: Some(1.2),
            }),
        ]
    );
    // What Glider says, Live's finished answers and when the user speaks are
    // shown; what the user said is not.
    seen.borrow_mut().clear();
    brain.say("say", json!({"text": "Opening your notes"}));
    brain.say(
        "live.transcript",
        json!({"role": "user", "text": "open my no", "final": false}),
    );
    brain.say(
        "live.transcript",
        json!({"role": "user", "text": "open my notes", "final": true}),
    );
    brain.say(
        "live.transcript",
        json!({"role": "agent", "text": "Done.", "final": true}),
    );
    brain.say("live.activity", json!({"who": "user", "active": true}));
    brain.say("live.activity", json!({"who": "agent", "active": true}));
    brain.say("live.activity", json!({"who": "user", "active": false}));
    for _ in 0..7 {
        c.pump(T).unwrap();
    }
    assert_eq!(
        *seen.borrow(),
        vec![
            PointerEvent::Said("Opening your notes".into()),
            PointerEvent::Replied("Done.".into()),
            PointerEvent::Hearing(true),
            PointerEvent::Hearing(false),
        ]
    );
}

#[test]
fn confirmations_are_denied_and_queries_never_read_other_apps() {
    let (mut c, mut brain, h) = session(Mode::DryRun, false);
    assert_eq!(c.cfg.confirm, ConfirmPolicy::Deny);
    brain.say(
        "confirm.request",
        json!({"confirm_id": "k1", "cmd_id": "c1", "summary": "press return (send)", "countdown_s": 60}),
    );
    c.pump(T).unwrap();
    assert_eq!(
        brain.expect("confirm.reply"),
        json!({"confirm_id": "k1", "approved": false})
    );
    brain.say("ax.query", json!({"query_id": "q1"}));
    c.pump(T).unwrap();
    assert_eq!(
        brain.expect("ax.result"),
        json!({"query_id": "q1", "app": null, "elements": []})
    );
    assert!(h.ax_reads.borrow().is_empty());
}

#[test]
fn search_reaches_past_the_cutoff_without_changing_regular_tables_or_reusing_coordinates() {
    let (mut c, mut brain, h) = session(Mode::DryRun, false);
    *h.front.borrow_mut() = Some(APP);
    let mut nodes = (0..200)
        .map(|i| button(&format!("Tab {i}"), [5, 5, 20, 10], true))
        .collect::<Vec<_>>();
    let mut secret = button("Draft private", [5, 10, 20, 10], true);
    secret.secure = true;
    secret.children.push(button("Draft child", [5, 10, 20, 10], true));
    let mut other = button("Draft foreign", [5, 10, 20, 10], true);
    other.owner = None;
    nodes.extend([
        secret,
        other,
        button("Draft outside", [9999, 10, 20, 10], true),
        button("Saved Drafts", [10, 100, 50, 20], true),
    ]);
    *h.tree.borrow_mut() = nodes;
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    brain.expect("media.frame.meta");

    for x in [10, 90] {
        h.tree.borrow_mut().last_mut().unwrap().rect[0] = x;
        brain.say("ax.query", json!({"query_id": "search", "terms": ["draft"]}));
        c.pump(T).unwrap();
        let reply = brain.expect("ax.result");
        let rows = reply["elements"].as_array().unwrap();
        assert_eq!(rows.len(), 150);
        assert_eq!(rows[149]["title"], "Saved Drafts");
        assert_eq!(rows[149]["x"], x);
        assert!(
            rows[..149]
                .iter()
                .all(|r| r["title"].as_str().unwrap().starts_with("Tab "))
        );
    }
    brain.say("ax.query", json!({"query_id": "plain"}));
    c.pump(T).unwrap();
    let reply = brain.expect("ax.result");
    for (i, row) in reply["elements"].as_array().unwrap().iter().enumerate() {
        assert_eq!(row["title"], format!("Tab {i}"));
        assert_eq!(row["n"], i + 1);
    }
}

#[test]
fn a_grid_goes_to_the_screen_in_its_own_place() {
    use glider_client_core::session::PointerEvent;
    let (mut c, mut brain, _h) = session(Mode::Drive, false);
    let shown = std::rc::Rc::new(std::cell::RefCell::new(Vec::new()));
    let sink = shown.clone();
    c.set_pointer(Box::new(move |e| {
        if matches!(e, PointerEvent::Numbers(_) | PointerEvent::Grid { .. }) {
            sink.borrow_mut().push(e);
        }
    }));
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    brain.expect("media.frame.meta");
    let marks = json!([[1, 0, 0, 40.5, 20], [2, 40.5, 0, 40.5, 20]]);
    for params in [
        json!({"marks": marks, "grid": true, "parts": true}),
        json!({"marks": marks, "grid": true, "zoom": [0, 0, 81, 20]}),
        json!({"marks": marks}),
        json!({"marks": [], "grid": true}),
    ] {
        brain.say("ink.draw", json!({"shape": "numbers", "params": params}));
        c.pump(T).unwrap();
    }
    let shown = shown.borrow();
    let [
        PointerEvent::Grid {
            cells,
            zoom: None,
            parts: true,
        },
        PointerEvent::Grid {
            zoom: Some(z),
            parts: false,
            ..
        },
        PointerEvent::Numbers(two),
        PointerEvent::Numbers(none),
    ] = &shown[..]
    else {
        panic!("{shown:?}");
    };
    assert_eq!((cells.len(), two, none.len()), (2, cells, 0));
    // The squares meet, and the magnified part is all of them.
    assert_eq!(cells[0].x + cells[0].w, cells[1].x);
    assert_eq!([z[0], z[1]], [cells[0].x, cells[0].y]);
    assert!((z[2] - 2.0 * cells[0].w).abs() < 1e-6 && (z[3] - cells[0].h).abs() < 1e-6);
}

#[test]
fn numbers_go_to_the_screen_and_everything_clickable_is_listed_for_them() {
    let (mut c, mut brain, h) = session(Mode::Drive, false);
    let shown = std::rc::Rc::new(std::cell::RefCell::new(Vec::new()));
    let sink = shown.clone();
    c.set_pointer(Box::new(move |e| {
        if let glider_client_core::session::PointerEvent::Numbers(m) = e {
            sink.borrow_mut().push(m);
        }
    }));
    *h.front.borrow_mut() = Some(APP);
    for i in 0..200 {
        h.tree
            .borrow_mut()
            .push(button(&format!("B{i}"), [i * 5, 10, 4, 10], true));
    }
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    brain.expect("media.frame.meta");
    brain.say("ax.query", json!({"query_id": "n", "clickable": true}));
    c.pump(T).unwrap();
    let rows = brain.expect("ax.result")["elements"].as_array().unwrap().len();
    assert_eq!(rows, 200, "past the usual table's 150");
    let marks = json!([
        [1, 0, 0, 1280, 800],
        [2, 10, 10, 20],
        ["x", 1, 1, 1, 1],
        [0, 1, 1, 1, 1]
    ]);
    brain.say("ink.draw", json!({"shape": "numbers", "params": {"marks": marks}}));
    brain.say("ink.draw", json!({"shape": "numbers", "params": {"marks": []}}));
    c.pump(T).unwrap();
    c.pump(T).unwrap();
    let shown = shown.borrow();
    assert_eq!(shown.len(), 2);
    // One good row, on the whole of what the frame shows; then none.
    assert_eq!((shown[0].len(), shown[0][0].n), (1, 1));
    assert!(shown[0][0].w > 0.0 && shown[1].is_empty());
}

#[test]
fn numbers_that_stay_are_a_setting_the_user_can_change_by_voice() {
    use glider_client_core::safety::{EVENT_TAG, UserEvent, UserEventKind};
    use glider_client_core::session::PointerEvent;
    let (client_end, brain_end) = mem_pair();
    let (backends, h) = fakes::backends(None);
    let mut cfg = ClientConfig::new("glider-test/0.1");
    cfg.keep_numbers = true;
    let mut brain = Brain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "glider/0.2"}));
    let mut c = Client::new(cfg, client_end, backends);
    c.start(Duration::from_secs(1)).unwrap();
    assert_eq!(brain.expect("session.create")["keep_numbers"], true);
    let shown = std::rc::Rc::new(std::cell::RefCell::new(Vec::new()));
    let sink = shown.clone();
    c.set_pointer(Box::new(move |e| sink.borrow_mut().push(e)));
    *h.front.borrow_mut() = Some(APP);
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    brain.expect("media.frame.meta");
    // A film says so; an ordinary window says nothing.
    for (full, said) in [(true, json!(true)), (false, Value::Null)] {
        *h.full_screen.borrow_mut() = full;
        brain.say("ax.query", json!({"query_id": "n", "clickable": true}));
        c.pump(T).unwrap();
        assert_eq!(brain.expect("ax.result")["full_screen"], said);
    }
    // After a scroll, Glider's own too, the screen is looked at once more.
    let at = |kind, tag| UserEvent { kind, tag, t: 1.0 };
    assert!(!c.screen_settled());
    c.on_user_event(at(UserEventKind::MouseMove, 0)).unwrap();
    std::thread::sleep(Duration::from_millis(220));
    assert!(!c.screen_settled(), "a moved mouse changes nothing");
    c.on_user_event(at(UserEventKind::Scroll, EVENT_TAG)).unwrap();
    assert!(!c.screen_settled(), "it may still be moving");
    std::thread::sleep(Duration::from_millis(220));
    assert!(c.screen_settled() && !c.screen_settled(), "once");
    brain.say(
        "ink.draw",
        json!({"shape": "numbers", "params": {"quiet": true, "marks": [[7, 0, 0, 40, 20]], "wraps": [7, "x"]}}),
    );
    brain.say("settings.changed", json!({"keep_numbers": false}));
    c.pump(T).unwrap();
    c.pump(T).unwrap();
    let shown = shown.borrow();
    assert!(matches!(&shown[0], PointerEvent::QuietNumbers(m, w) if m[0].n == 7 && w[..] == [7]));
    assert_eq!(shown[1], PointerEvent::KeepNumbers(false));
    c.on_user_event(at(UserEventKind::Scroll, 0)).unwrap();
    std::thread::sleep(Duration::from_millis(220));
    assert!(!c.screen_settled(), "off: no more looks than before");
}

#[test]
fn a_scroll_asks_only_where_the_posts_are() {
    let (mut c, mut brain, h) = session(Mode::Drive, false);
    *h.front.borrow_mut() = Some(APP);
    let post = |y: i64| AxNode {
        role: "article".into(),
        ..button("private words", [100, y, 400, 300], true)
    };
    *h.tree.borrow_mut() = vec![AxNode {
        role: "document".into(),
        children: vec![post(100), post(400), button("Reply", [120, 350, 60, 20], true)],
        ..button("Home", [0, 80, 1200, 700], true)
    }];
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    brain.expect("media.frame.meta");
    let mut roles = |ask: Value| {
        brain.say("ax.query", ask);
        c.pump(T).unwrap();
        let reply = brain.expect("ax.result");
        assert!(!reply.to_string().contains("private"), "{reply}");
        reply["elements"]
            .as_array()
            .unwrap()
            .iter()
            .map(|e| e["role"].as_str().unwrap().to_string())
            .collect::<Vec<_>>()
    };
    assert_eq!(
        roles(json!({"query_id": "a", "areas": true})),
        ["document", "article", "article"]
    );
    assert_eq!(
        roles(json!({"query_id": "b", "areas": true, "clickable": true})),
        ["button", "document", "article", "article"]
    );
}

#[test]
fn a_text_query_answers_with_places_and_only_drive_drops_the_selection() {
    for (mode, drops) in [(Mode::Drive, true), (Mode::DryRun, false)] {
        let (mut c, mut brain, h) = session(mode, false);
        *h.front.borrow_mut() = Some(APP);
        h.tree
            .borrow_mut()
            .push(button("Secret name", [600, 300, 80, 30], true));
        assert!(c.capture_once().unwrap());
        brain.expect("media");
        brain.expect("media.frame.meta");
        let ask = |brain: &mut Brain, c: &mut Client<MemTransport>| {
            brain.say(
                ev::AX_QUERY,
                json!({"query_id": "t", "text": "fixed rate", "deselect": true}),
            );
            c.pump(T).unwrap();
            brain.expect(ev::AX_RESULT)
        };
        // An app that cannot tell: no `spots`, so not the same as "nowhere".
        let reply = ask(&mut brain, &mut c);
        assert!(
            reply.get("spots").is_none() && reply["elements"] == json!([]),
            "{reply}"
        );
        *h.text.borrow_mut() = Some(TextSpots {
            spots: vec![vec![[10, 20, 30, 12], [5, 40, 60, 12]]],
            selected: true,
        });
        let reply = ask(&mut brain, &mut c);
        assert_eq!(reply["spots"], json!([[[10, 20, 30, 12], [5, 40, 60, 12]]]));
        assert_eq!((&reply["selected"], &reply["elements"]), (&json!(true), &json!([])));
        assert!(!reply.to_string().contains("fixed"), "places only, never the words");
        assert_eq!(h.text_asked.borrow().last(), Some(&("fixed rate".to_string(), drops)));
        // Glider's own window in front: nothing is read.
        *h.front.borrow_mut() = Some(TargetBinding {
            pid: std::process::id(),
            start_time: 1,
        });
        let asked = h.text_asked.borrow().len();
        assert!(ask(&mut brain, &mut c).get("spots").is_none());
        assert_eq!(h.text_asked.borrow().len(), asked);
    }
}

#[test]
fn a_page_is_scrolled_to_words_in_drive_mode_only() {
    for (mode, acts) in [(Mode::Drive, true), (Mode::DryRun, false), (Mode::Guide, false)] {
        let (mut c, mut brain, h) = session(mode, false);
        *h.front.borrow_mut() = Some(APP);
        for (words, place, answer) in [("refund policy", 2, json!(2)), ("Missing", 1, json!(0))] {
            brain.say(ev::AX_QUERY, json!({"query_id": "r", "text": words, "reveal": place}));
            c.pump(T).unwrap();
            let reply = brain.expect(ev::AX_RESULT);
            assert_eq!(reply.get("revealed"), acts.then_some(&answer), "{mode:?} {reply}");
            assert!(reply.get("spots").is_none() && !reply.to_string().contains(words));
        }
        assert_eq!(h.revealed.borrow().len(), if acts { 2 } else { 0 });
        h.revealed.borrow_mut().clear();
        for (name, answer) in [("Subscribe", json!(1)), ("Missing", json!(0))] {
            brain.say(ev::AX_QUERY, json!({"query_id": "c", "reveal_control": name}));
            c.pump(T).unwrap();
            let reply = brain.expect(ev::AX_RESULT);
            assert_eq!(reply.get("revealed"), acts.then_some(&answer), "{mode:?} {reply}");
            assert!(reply["elements"] == json!([]) && !reply.to_string().contains(name));
        }
        assert_eq!(h.revealed.borrow().len(), if acts { 2 } else { 0 });
        assert!(h.text_asked.borrow().is_empty());
    }
}

#[test]
fn full_screen_queries_read_the_app_in_front_and_never_glider_itself() {
    // Live shares the whole screen and has no bound app: a lookup reads the
    // app in front (what is on the shared screen), as the macOS client does.
    let (mut c, mut brain, h) = session(Mode::Drive, false);
    h.tree.borrow_mut().push(button("Post", [600, 300, 80, 30], true));
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    brain.expect("media.frame.meta");

    *h.front.borrow_mut() = Some(APP);
    brain.say("ax.query", json!({"query_id": "q1"}));
    c.pump(T).unwrap();
    let res = brain.expect("ax.result");
    assert_eq!(res["app"], json!(null));
    assert_eq!(res["elements"].as_array().unwrap().len(), 1, "{res}");
    assert_eq!(*h.ax_reads.borrow(), vec![APP]);

    // Glider's own window in front: nothing is read.
    *h.front.borrow_mut() = Some(TargetBinding {
        pid: std::process::id(),
        start_time: 1,
    });
    brain.say("ax.query", json!({"query_id": "q2"}));
    c.pump(T).unwrap();
    assert_eq!(brain.expect("ax.result")["elements"], json!([]));
    assert_eq!(h.ax_reads.borrow().len(), 1);
}

fn feed(mode: Mode) -> (Client<MemTransport>, Brain, FakeHandles) {
    let (mut c, mut brain, h) = session(mode, false);
    c.cfg.platform = Some("windows".into());
    c.cfg.drive_consent = true;
    *h.front.borrow_mut() = Some(APP);
    let post = |y: i64, text: &str, count: &str| AxNode {
        role: "article".into(),
        rect: [200, y, 500, 200],
        owner: Some(APP),
        children: vec![
            AxNode {
                role: "text".into(),
                ..button(text, [260, y + 20, 300, 20], true)
            },
            button(count, [420, y + 150, 80, 28], true),
        ],
        ..Default::default()
    };
    *h.tree.borrow_mut() = vec![AxNode {
        role: "document".into(),
        children: vec![
            post(100, "First post", "7 Likes. Like"),
            post(300, "Second post", "4 Likes. Like"),
        ],
        ..button("Home / X", [10, 80, 1200, 700], true)
    }];
    c.capture_once().unwrap();
    brain.expect("media");
    brain.expect(ev::FRAME_META);
    (c, brain, h)
}

fn post_command(c: &mut Client<MemTransport>, brain: &mut Brain, verb: &str) -> Value {
    brain.say(ev::AX_QUERY, json!({"query_id":"q", "terms":["like"],"controls":true}));
    c.pump(T).unwrap();
    let result = brain.expect(ev::AX_RESULT);
    let table = result["table"].as_str().unwrap();
    let button = result["elements"]
        .as_array()
        .unwrap()
        .iter()
        .find(|e| matches!(e["role"].as_str(), Some("button" | "link")) && e["y"] == 450)
        .unwrap();
    let n = &button["n"];
    json!({"cmd_id":"post", "line":format!("{verb} #{n}"), "frame_seq":1, "element":{"table":table,"n":n}})
}

#[test]
fn web_controls_bind_links_and_buttons_to_the_requested_row() {
    for role in ["row", "aria_row", "cell", "aria_cell", "group"] {
        for changed in [false, true] {
            let (mut c, mut brain, h) = feed(Mode::Drive);
            {
                let page = &mut h.tree.borrow_mut()[0];
                page.title = Some("Invoices".into());
                for (index, row) in page.children.iter_mut().enumerate() {
                    row.role = role.into();
                    row.children[0].title = Some(format!("Invoice {index}"));
                    row.children[1].title = Some("Download".into());
                    row.children[1].role = "link".into();
                }
            }
            let press = post_command(&mut c, &mut brain, "press");
            if changed {
                h.tree.borrow_mut()[0].children[1].children[0].title = Some("Different invoice".into());
            }
            let result = command(&mut brain, &mut c, json!([press]));
            let allowed = !changed && role != "group";
            assert_eq!(result[0]["ok"], allowed, "{role}: {result:?}");
            assert_eq!(h.acted.borrow().len(), usize::from(allowed));
            assert!(h.posted.borrow().is_empty());
        }
    }
}

#[test]
fn a_unique_standalone_web_button_is_valid_only_on_the_same_page() {
    for changed in [false, true] {
        let (mut c, mut brain, h) = feed(Mode::Drive);
        h.tree.borrow_mut()[0].children = vec![button("Save", [420, 450, 80, 28], true)];
        let press = post_command(&mut c, &mut brain, "press");
        if changed {
            h.tree.borrow_mut()[0].title = Some("Different screen".into());
        }
        let result = command(&mut brain, &mut c, json!([press]));
        assert_eq!(result[0]["ok"], !changed);
        assert_eq!(h.acted.borrow().len(), usize::from(!changed));
        assert!(h.posted.borrow().is_empty());
    }
}

#[test]
fn an_article_press_is_native_and_single_use() {
    for mode in [Mode::Drive, Mode::DryRun] {
        let (mut c, mut brain, h) = feed(mode);
        let press = post_command(&mut c, &mut brain, "press");
        // A counter in the unrelated post changed while the gate decided.
        h.tree.borrow_mut()[0].children[0].children[1].title = Some("8 Likes. Like".into());
        brain.say("computer.label.updated", json!({"label":"Working"}));
        c.pump(T).unwrap();
        let results = command(&mut brain, &mut c, json!([press, press]));
        assert_eq!(results[0]["ok"], true, "{results:?}");
        assert_eq!(results[1]["error"], "target_changed");
        assert_eq!(*h.ax_reads.borrow(), [APP, APP]);
        assert!(h.posted.borrow().is_empty());
        if mode == Mode::Drive {
            assert_eq!(*h.acted.borrow(), [("4 Likes. Like".into(), AxAction::Press)]);
        } else {
            assert!(h.acted.borrow().is_empty());
        }
    }
}

#[test]
fn no_press_on_a_changed_post_even_with_an_identical_button() {
    for reason in [
        "body",
        "swapped",
        "button",
        "overlay",
        "outside",
        "reused_pid",
        "new_query",
        "focus",
        "no_consent",
    ] {
        let (mut c, mut brain, h) = feed(Mode::Drive);
        let press = post_command(&mut c, &mut brain, if reason == "focus" { "focus" } else { "press" });
        {
            let page = &mut h.tree.borrow_mut()[0];
            let post = &mut page.children[1];
            match reason {
                "body" => post.children[0].title = Some("Replacement post".into()),
                "swapped" => post.children[1].title = Some("5 Likes. Unlike".into()),
                "button" => post.children[1].enabled = false,
                "overlay" => page.children.push(button("Like", [421, 150 + 300, 80, 28], true)),
                "outside" => {
                    // The button still overlaps the post, but is no longer its child.
                    let moved = post.children.pop().unwrap();
                    page.children.push(moved);
                }
                "reused_pid" => *h.front.borrow_mut() = Some(TargetBinding { start_time: 2, ..APP }),
                "no_consent" => c.cfg.drive_consent = false,
                _ => {}
            }
        }
        if reason == "new_query" {
            brain.say(ev::AX_QUERY, json!({"query_id":"plain"}));
            c.pump(T).unwrap();
            assert!(brain.expect(ev::AX_RESULT).get("table").is_none());
        }
        let results = command(&mut brain, &mut c, json!([press]));
        assert_eq!(results[0]["ok"], false, "{reason}: {results:?}");
        assert!(h.acted.borrow().is_empty() && h.posted.borrow().is_empty());
    }
}

#[test]
fn a_takeover_during_the_post_recheck_acks_only_the_interruption() {
    let (mut c, mut brain, h) = feed(Mode::Drive);
    let press = post_command(&mut c, &mut brain, "press");
    c.set_user_monitor(monitor(vec![vec![], vec![CLICK]]));
    brain.say(ev::COMMANDS, json!({"cmds":[press]}));
    c.pump(T).unwrap();
    assert_eq!(brain.expect(ev::INPUT_NACK)["cmd_ids"], json!(["post"]));
    assert_eq!(brain.expect(ev::COMMAND_RESULTS)["results"][0]["ok"], false);
    assert!(brain.idle());
    assert!(h.acted.borrow().is_empty() && h.posted.borrow().is_empty());
}

#[test]
fn private_background_session_acts_on_the_target_without_the_pointer() {
    let (mut c, mut brain, h) = session(Mode::Background, true);
    h.tree.borrow_mut().extend([
        button("Search", [600, 300, 80, 30], true),
        button("Later", [100, 100, 80, 30], false),
    ]);
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    let meta = brain.expect("media.frame.meta");
    assert_eq!(meta["region"], json!([92.0, 92.0, 816.0, 516.0]));
    assert_eq!(meta["windows"], json!(1));
    let table = brain.expect("ax.elements");
    assert_eq!(table["table"], json!("t1"));
    assert_eq!(table["elements"][0]["title"], json!("Search"));
    assert_eq!(table["elements"][1]["enabled"], json!(false));
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    brain.expect("media.frame.meta");
    assert_eq!(brain.expect("ax.elements")["unchanged"], json!(true));
    let clicks = std::rc::Rc::new(std::cell::RefCell::new(Vec::new()));
    let sink = clicks.clone();
    c.set_pointer(Box::new(move |e| {
        if let glider_client_core::session::PointerEvent::Target { click, .. } = e {
            sink.borrow_mut().push(click);
        }
    }));

    let el = |n| json!({"table": "t1", "n": n});
    let r = command(
        &mut brain,
        &mut c,
        json!([
            {"cmd_id": "c1", "line": "press #1", "frame_seq": 2, "mode": "background", "element": el(1)},
            {"cmd_id": "c2", "line": "type #1 \"Jev\"", "frame_seq": 2, "mode": "background", "element": el(1)},
            {"cmd_id": "c3", "line": "press #2", "frame_seq": 2, "mode": "background", "element": el(2)},
            {"cmd_id": "c4", "line": "press #1", "frame_seq": 2, "mode": "background", "element": {"table": "t9", "n": 1}},
            {"cmd_id": "c5", "line": "click 10 10", "frame_seq": 2, "mode": "background"},
        ]),
    );
    assert_eq!(r[0]["observed"]["via"], json!("ax-press"));
    assert_eq!(r[1]["observed"]["via"], json!("ax-insert"));
    assert_eq!(r[2]["error"], json!("element_disabled"));
    assert_eq!(r[3]["error"], json!("stale_target"));
    assert_eq!(r[4]["observed"]["via"], json!("pid-events"));
    assert_eq!(h.acted.borrow().len(), 2);
    // The pointer ripples where a press or a click went out, not where text
    // was typed or a line was refused.
    assert_eq!(*clicks.borrow(), vec![true, false, true]);
    assert!(h.posted.borrow().iter().all(|(m, _)| *m == Mode::Background));

    // The element moved: the old table no longer holds.
    h.tree.borrow_mut()[0].rect = [10, 10, 80, 30];
    let r = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "c6", "line": "press #1", "frame_seq": 2, "mode": "background", "element": el(1)}]),
    );
    assert_eq!(r[0]["error"], json!("stale_target"));
    // Queries answer with the target's elements only.
    brain.say("ax.query", json!({"query_id": "q1"}));
    c.pump(T).unwrap();
    let res = brain.expect("ax.result");
    assert_eq!(res["app"], json!("FixtureApp"));
    assert_eq!(res["elements"].as_array().unwrap().len(), 2);
    assert!(h.ax_reads.borrow().iter().all(|b| *b == APP));
}

#[test]
fn background_refuses_focus_stealing_element_lines_and_says_why() {
    // #747: in Background mode a focus line, or a press on a text field (which
    // focuses it), would pull the target to the front. The client refuses it
    // before the backend is called, and the refusal goes back to the brain as
    // a failed result with a reason, never dropped.
    let (mut c, mut brain, h) = session(Mode::Background, true);
    let field = AxNode {
        role: "field".into(),
        title: Some("Name".into()),
        enabled: true,
        owner: Some(APP),
        rect: [300, 400, 200, 30],
        ..Default::default()
    };
    h.tree
        .borrow_mut()
        .extend([button("Search", [600, 300, 80, 30], true), field]);
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    brain.expect("media.frame.meta");
    let table = brain.expect("ax.elements");
    assert_eq!(table["elements"][0]["title"], json!("Search"));
    assert_eq!(table["elements"][1]["role"], json!("field"));

    let el = |n| json!({"table": "t1", "n": n});
    let r = command(
        &mut brain,
        &mut c,
        json!([
            {"cmd_id": "c1", "line": "focus #1", "frame_seq": 1, "mode": "background", "element": el(1)},
            {"cmd_id": "c2", "line": "press #2", "frame_seq": 1, "mode": "background", "element": el(2)},
            {"cmd_id": "c3", "line": "focus #2", "frame_seq": 1, "mode": "background", "element": el(2)},
            {"cmd_id": "c4", "line": "press #1", "frame_seq": 1, "mode": "background", "element": el(1)},
            {"cmd_id": "c5", "line": "type #2 \"Ada\"", "frame_seq": 1, "mode": "background", "element": el(2)},
        ]),
    );
    assert_eq!(r.len(), 5, "every line gets a result: {r:?}");
    for (i, id) in ["c1", "c2", "c3"].iter().enumerate() {
        assert_eq!(r[i]["cmd_id"], json!(id));
        assert_eq!(r[i]["ok"], json!(false), "{id} is refused: {}", r[i]);
        let why = r[i]["error"].as_str().expect("a refusal carries its reason");
        assert!(why.starts_with("background_focus: "), "{why}");
        assert!(why.contains("Drive mode"), "the reason says what to do instead: {why}");
    }
    // Pressing a button and typing into a field still run in Background.
    assert_eq!(r[3]["observed"]["via"], json!("ax-press"));
    assert_eq!(r[4]["observed"]["via"], json!("ax-insert"));
    let acted = h.acted.borrow();
    assert_eq!(acted.len(), 2, "the refused lines never reached the backend: {acted:?}");
    assert!(acted.iter().all(|(_, a)| *a != AxAction::Focus));
}

#[test]
fn private_capture_stops_for_good_when_the_pid_is_reused() {
    let (mut c, mut brain, h) = session(Mode::DryRun, true);
    assert!(c.capture_once().unwrap());
    while !brain.idle() {}
    h.alive.borrow_mut().insert(APP.pid, 999); // same pid, another process
    assert!(!c.capture_once().unwrap());
    h.alive.borrow_mut().insert(APP.pid, APP.start_time);
    assert!(!c.capture_once().unwrap(), "latched");
    assert!(brain.idle(), "nothing sent after the guard tripped");
    assert_eq!(*h.grabs.borrow(), 2);
    assert!(c.log.iter().any(|l| l.contains("pid was reused")));
}

#[test]
fn escape_twice_nacks_and_stops_every_later_command() {
    let (mut c, mut brain, h) = session(Mode::Background, true);
    c.capture_once().unwrap();
    while !brain.idle() {}
    let esc = |t| UserEvent {
        kind: UserEventKind::KeyDown { escape: true },
        tag: 0,
        t,
    };
    assert_eq!(c.on_user_event(esc(1.0)).unwrap(), Decision::Ignore);
    assert_eq!(c.on_user_event(esc(1.4)).unwrap(), Decision::KillAll);
    assert_eq!(
        brain.expect("computer.input.nack"),
        json!({"scope": "escape", "cmd_ids": [], "released": []})
    );
    assert!(c.stopped());
    let r = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "c1", "line": "click 10 10", "frame_seq": 1, "mode": "background"}]),
    );
    assert_eq!(r[0]["ok"], json!(false));
    assert!(h.posted.borrow().is_empty());
    assert!(!c.capture_once().unwrap());
}

#[test]
fn guide_mode_refuses_every_acting_command_and_posts_nothing() {
    let (mut c, mut brain, h) = session(Mode::Guide, true);
    h.tree.borrow_mut().push(button("Search", [600, 300, 80, 30], true));
    assert!(c.capture_once().unwrap());
    while !brain.idle() {}
    let el = json!({"table": "t1", "n": 1});
    // A brain (buggy or compromised) sending acting lines in guide: every one refused here.
    let r = command(
        &mut brain,
        &mut c,
        json!([
            {"cmd_id": "c1", "line": "click 10 10", "frame_seq": 1, "mode": "guide"},
            {"cmd_id": "c2", "line": "press return", "frame_seq": 1},
            {"cmd_id": "c3", "line": "type \"hi\"", "frame_seq": 1, "mode": "guide"},
            {"cmd_id": "c4", "line": "press #1", "frame_seq": 1, "mode": "guide", "element": el},
            {"cmd_id": "c5", "line": "focus #1", "frame_seq": 1, "mode": "guide", "element": el},
            {"cmd_id": "c6", "line": "scroll 10 10 0 3", "frame_seq": 1, "mode": "guide"},
            {"cmd_id": "c7", "line": "say \"It is the blue button\"", "frame_seq": 1, "mode": "guide"},
        ]),
    );
    for res in &r[..6] {
        assert_eq!(res["ok"], json!(false), "{res}");
        assert_eq!(res["error"], json!("bad_command: guide mode never acts"), "{res}");
    }
    assert_eq!(r[6]["observed"]["via"], json!("noop"), "say is not input");
    assert!(h.posted.borrow().is_empty(), "nothing posted in guide");
    assert!(h.acted.borrow().is_empty(), "no accessibility action in guide");
}

#[test]
fn windows_private_session_announces_the_selected_display_before_the_first_frame() {
    use glider_client_core::backend::{Capture, Frame};
    use glider_client_core::privacy::{CapturePlan, WindowInfo};

    struct Screens(fakes::FakeCapture);

    impl Capture for Screens {
        fn displays(&self) -> Vec<DisplayInfo> {
            let screen = |id, origin| DisplayInfo {
                id,
                origin,
                ..self.0.display.clone()
            };
            vec![
                screen(1, [0.0, 0.0]),
                screen(3, [1280.0, 0.0]),
                screen(7, [-1280.0, -200.0]),
            ]
        }
        fn display_bounds(&self, display: u32) -> Option<[f64; 4]> {
            let d = self.displays().into_iter().find(|d| d.id == display)?;
            Some([d.origin[0], d.origin[1], d.width_pt, d.height_pt])
        }
        fn windows(&self) -> Vec<WindowInfo> {
            vec![WindowInfo {
                owner: APP,
                rect: [-1280.0, -200.0, 1280.0, 800.0],
                on_screen: true,
            }]
        }
        fn grab(&mut self, display: u32, plan: &CapturePlan) -> Result<Frame, String> {
            self.0.grab(display, plan)
        }
    }

    let (client_end, brain_end) = mem_pair();
    let mut brain = Brain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "test"}));
    let (mut backends, h) = fakes::backends(Some(APP));
    backends.capture = Box::new(Screens(fakes::FakeCapture {
        owner: Some(APP),
        ..Default::default()
    }));
    let mut cfg = ClientConfig::new("glider-windows/0.1");
    cfg.scope = CaptureScope::Private {
        display: 7,
        binding: APP,
        name: "FixtureApp".into(),
    };
    let mut c = Client::new(cfg, client_end, backends);
    c.start(T).unwrap();
    let create: SessionCreate = serde_json::from_value(brain.expect("session.create")).unwrap();
    assert_eq!(create.displays.iter().map(|d| d.id).collect::<Vec<_>>(), [7, 1, 3]);
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    let meta = brain.expect("media.frame.meta");
    assert_eq!(meta["display"], 7);
    assert_eq!(meta["region"], json!([-1280.0, -200.0, 1280.0, 800.0]));
    brain.expect("ax.elements");
    let r = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "p", "line": "click 10 10", "frame_seq": 1, "mode": "dry-run"}]),
    );
    assert_eq!(r[0]["observed"]["planned"][0], "mouse_move -1269.5 -189.5");
    assert!(h.posted.borrow().is_empty());
}

#[test]
fn each_capture_cycle_reads_the_live_display_layout() {
    // Public #748: a monitor moved after startup. The session refreshes the
    // layout before it reads bounds, so the frame's region follows the
    // monitor instead of the startup coordinates (Private mode found no
    // target window there before).
    use glider_client_core::backend::{Capture, Frame};
    use glider_client_core::privacy::{CapturePlan, WindowInfo};
    use std::cell::Cell;
    use std::rc::Rc;

    struct Moving {
        inner: fakes::FakeCapture,
        /// Where the OS has the monitor now; `live` catches up on refresh.
        os: Rc<Cell<[f64; 2]>>,
        live: [f64; 2],
    }

    impl Capture for Moving {
        fn refresh(&mut self) {
            self.live = self.os.get();
        }
        fn displays(&self) -> Vec<DisplayInfo> {
            vec![DisplayInfo {
                origin: self.live,
                ..self.inner.display.clone()
            }]
        }
        fn display_bounds(&self, _display: u32) -> Option<[f64; 4]> {
            let d = &self.inner.display;
            Some([self.live[0], self.live[1], d.width_pt, d.height_pt])
        }
        fn windows(&self) -> Vec<WindowInfo> {
            // Windows are always read live, as on Windows.
            let o = self.os.get();
            vec![WindowInfo {
                owner: APP,
                rect: [o[0] + 10.0, o[1] + 10.0, 400.0, 300.0],
                on_screen: true,
            }]
        }
        fn grab(&mut self, display: u32, plan: &CapturePlan) -> Result<Frame, String> {
            self.inner.grab(display, plan)
        }
    }

    let os = Rc::new(Cell::new([0.0, 0.0]));
    let (client_end, brain_end) = mem_pair();
    let mut brain = Brain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "test"}));
    let (mut backends, _h) = fakes::backends(Some(APP));
    backends.capture = Box::new(Moving {
        inner: fakes::FakeCapture {
            owner: Some(APP),
            ..Default::default()
        },
        os: os.clone(),
        live: [0.0, 0.0],
    });
    let mut cfg = ClientConfig::new("glider-windows/0.1");
    cfg.scope = CaptureScope::Private {
        display: 1,
        binding: APP,
        name: "FixtureApp".into(),
    };
    let mut c = Client::new(cfg, client_end, backends);
    c.start(T).unwrap();
    brain.expect("session.create");
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    assert_eq!(
        brain.expect("media.frame.meta")["region"],
        json!([2.0, 2.0, 416.0, 316.0])
    );
    brain.expect("ax.elements");

    // The user moves the monitor 1280 points right and 200 down. The
    // window keeps its place on it; the region (8 points of padding)
    // follows.
    os.set([1280.0, 200.0]);
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    assert_eq!(
        brain.expect("media.frame.meta")["region"],
        json!([1282.0, 202.0, 416.0, 316.0])
    );
}

#[test]
fn session_create_carries_the_platform() {
    let (client_end, brain_end) = mem_pair();
    let mut brain = Brain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "glider/0.2"}));
    let mut c = Client::new(
        ClientConfig::new("glider-windows/0.1"),
        client_end,
        fakes::backends(None).0,
    );
    c.start(Duration::from_secs(1)).unwrap();
    assert_eq!(brain.expect("session.create")["platform"], json!("windows"));
    let (_, mut brain2) = {
        let (client_end, brain_end) = mem_pair();
        let mut b = Brain(brain_end);
        b.say("session.created", json!({"session": "s_2", "brain": "glider/0.2"}));
        let mut c = Client::new(
            ClientConfig::new("glider-test/0.1"),
            client_end,
            fakes::backends(None).0,
        );
        c.start(Duration::from_secs(1)).unwrap();
        (c, b)
    };
    assert_eq!(
        brain2.expect("session.create").get("platform"),
        None,
        "absent means macos"
    );
}

fn drive_session() -> (Client<MemTransport>, Brain, FakeHandles) {
    let (client_end, brain_end) = mem_pair();
    let (backends, handles) = fakes::backends(None);
    let mut cfg = ClientConfig::new("glider-test/0.1");
    cfg.mode = Mode::Drive;
    cfg.drive_consent = true;
    let mut brain = Brain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "glider/0.2"}));
    let mut c = Client::new(cfg, client_end, backends);
    c.start(Duration::from_secs(1)).unwrap();
    brain.expect("session.create");
    assert!(c.capture_once().unwrap());
    while !brain.idle() {}
    (c, brain, handles)
}

fn cmd(id: &str, line: &str) -> Value {
    json!({"cmd_id": id, "line": line, "frame_seq": 1, "mode": "drive"})
}

/// A monitor that hands out one batch of user events per poll, in order.
fn monitor(polls: Vec<Vec<UserEvent>>) -> Box<dyn FnMut() -> Vec<UserEvent>> {
    let mut polls = polls.into_iter();
    Box::new(move || polls.next().unwrap_or_default())
}

const CLICK: UserEvent = UserEvent {
    kind: UserEventKind::MouseDown,
    tag: 0,
    t: 1.0,
};

fn esc(t: f64) -> UserEvent {
    UserEvent {
        kind: UserEventKind::KeyDown { escape: true },
        tag: 0,
        t,
    }
}

#[test]
fn escape_twice_releases_what_the_agent_holds() {
    let (mut c, mut brain, h) = drive_session();
    let r = command(
        &mut brain,
        &mut c,
        json!([cmd("c1", "hold control"), cmd("c2", "hold mouse")]),
    );
    assert!(r.iter().all(|r| r["ok"] == json!(true)), "{r:?}");
    assert_eq!(h.held.borrow().names(), ["control", "mouse_left"]);
    c.on_user_event(esc(1.0)).unwrap();
    // The first Esc while the agent holds keys is already a takeover: it lets go.
    let first = brain.expect("computer.input.nack");
    assert_eq!(first["scope"], json!("user-input"));
    assert_eq!(first["released"], json!(["control", "mouse_left"]));
    assert_eq!(c.on_user_event(esc(1.3)).unwrap(), Decision::KillAll);
    assert_eq!(brain.expect("computer.input.nack")["scope"], json!("escape"));
    assert!(h.held.borrow().is_empty());
    let posted = h.posted.borrow();
    let tail: Vec<String> = posted.iter().rev().take(2).map(|(_, e)| e.to_string()).collect();
    assert_eq!(
        tail,
        ["key_up control", "mouse_up left"],
        "button up, then the key, actually posted"
    );
}

#[test]
fn escape_twice_still_stops_and_lets_go_when_the_brain_cannot_be_told() {
    // A hung or vanished brain: the user's own stop must not end as an error.
    let (mut c, mut brain, h) = drive_session();
    let r = command(&mut brain, &mut c, json!([cmd("c1", "hold control")]));
    assert_eq!(r[0]["ok"], json!(true), "{r:?}");
    drop(brain);
    // The first Esc is a takeover (the agent holds a key): it lets go, and
    // telling the gone brain fails like any send.
    assert!(c.on_user_event(esc(1.0)).is_err());
    assert!(h.held.borrow().is_empty());
    assert_eq!(c.on_user_event(esc(1.3)).unwrap(), Decision::KillAll);
    assert!(c.stopped());
    assert!(
        c.log
            .iter()
            .any(|l| l.starts_with("stopped, but the brain was not told")),
        "{:?}",
        c.log
    );
}

#[test]
fn the_stop_buttons_two_escs_stop_the_run_even_when_the_brain_is_gone() {
    // Stop sends both Escs in one poll. The first is a takeover the gone brain
    // cannot be told about; it must not hide the second, which stops the run.
    let (mut c, mut brain, h) = drive_session();
    let r = command(&mut brain, &mut c, json!([cmd("c1", "hold shift")]));
    assert_eq!(r[0]["ok"], json!(true), "{r:?}");
    drop(brain);
    c.set_user_monitor(monitor(vec![vec![esc(1.0), esc(1.2)]]));
    assert_eq!(c.poll_user().unwrap(), Decision::KillAll);
    assert!(c.stopped());
    assert!(h.held.borrow().is_empty());
    // Stopped: later events tell the brain nothing more.
    assert_eq!(c.on_user_event(esc(2.0)).unwrap(), Decision::Ignore);
}

#[test]
fn a_stop_mid_drag_lets_go_where_the_button_went_down() {
    // Esc twice, a takeover or exit while the agent drags: letting go over
    // whatever the pointer was dragged onto would fire it.
    let lines = ["move 10 72", "hold mouse", "move 640 360"];
    for stop in ["esc", "exit"] {
        let (mut c, mut brain, h) = drive_session();
        let batch: Vec<Value> = lines
            .iter()
            .enumerate()
            .map(|(i, l)| cmd(&format!("c{i}"), l))
            .collect();
        let r = command(&mut brain, &mut c, json!(batch));
        assert!(r.iter().all(|r| r["ok"] == json!(true)), "{r:?}");
        let down = h.posted.borrow()[0].1.to_string(); // the move before the button went down
        if stop == "esc" {
            c.on_user_event(esc(1.0)).unwrap();
        } else {
            drop(c);
        }
        let posted = h.posted.borrow();
        let tail: Vec<String> = posted.iter().rev().take(2).rev().map(|(_, e)| e.to_string()).collect();
        assert_eq!(tail, [down.as_str(), "mouse_up left"], "{stop}");
        assert!(h.held.borrow().is_empty());
    }
    // The brain's own `release all` ends the drag where the pointer is.
    let (mut c, mut brain, h) = drive_session();
    let mut batch: Vec<Value> = lines
        .iter()
        .enumerate()
        .map(|(i, l)| cmd(&format!("c{i}"), l))
        .collect();
    batch.push(cmd("c9", "release all"));
    command(&mut brain, &mut c, json!(batch));
    let posted: Vec<String> = h.posted.borrow().iter().map(|(_, e)| e.to_string()).collect();
    assert_eq!(posted.len(), 4, "{posted:?}"); // no move back
    assert_eq!(posted[3], "mouse_up left");
}

#[test]
fn takeover_fires_while_a_batch_runs_and_the_rest_never_runs() {
    let (mut c, mut brain, h) = drive_session();
    // Nothing before c1; the user clicks before c2.
    c.set_user_monitor(monitor(vec![vec![], vec![CLICK]]));
    brain.say(
        "computer.commands",
        json!({"cmds": [cmd("c1", "hold shift"), cmd("c2", "press a"), cmd("c3", "press b")]}),
    );
    c.pump(T).unwrap();
    let nack = brain.expect("computer.input.nack");
    assert_eq!(
        nack,
        json!({"scope": "user-input", "cmd_ids": ["c2", "c3"], "released": ["shift"]})
    );
    let results = brain.expect("computer.command.results")["results"]
        .as_array()
        .unwrap()
        .clone();
    assert_eq!(results[0]["ok"], json!(true));
    for r in &results[1..] {
        assert_eq!(r["error"], json!("bad_command: interrupted by the user"));
    }
    let keys: Vec<String> = h.posted.borrow().iter().map(|(_, e)| e.to_string()).collect();
    assert_eq!(
        keys,
        ["key_down shift", "key_up shift"],
        "c2 and c3 never posted, shift let go"
    );
}

#[test]
fn escape_twice_mid_batch_stops_before_the_next_command_in_any_mode() {
    // Background: takeover is off, Esc twice still stops the batch at once.
    let (mut c, mut brain, h) = session(Mode::Background, true);
    c.capture_once().unwrap();
    while !brain.idle() {}
    c.set_user_monitor(monitor(vec![vec![], vec![esc(1.0), esc(1.2)]]));
    let bg = |id: &str, n: u32| json!({"cmd_id": id, "line": format!("click {n} {n}"), "frame_seq": 1, "mode": "background"});
    brain.say(
        "computer.commands",
        json!({"cmds": [bg("c1", 10), bg("c2", 20), bg("c3", 30)]}),
    );
    c.pump(T).unwrap();
    assert_eq!(
        brain.expect("computer.input.nack"),
        json!({"scope": "escape", "cmd_ids": ["c2", "c3"], "released": []})
    );
    let results = brain.expect("computer.command.results")["results"]
        .as_array()
        .unwrap()
        .clone();
    assert_eq!(
        results.iter().map(|r| r["ok"].as_bool().unwrap()).collect::<Vec<_>>(),
        [true, false, false]
    );
    assert!(c.stopped());
    assert_eq!(h.posted.borrow().len(), 3, "only c1's move, down and up");
    // Every later batch is refused.
    let r = command(&mut brain, &mut c, json!([bg("c4", 40)]));
    assert_eq!(r[0]["error"], json!("bad_command: stopped by the user"));
    assert_eq!(h.posted.borrow().len(), 3);
}

#[test]
fn the_runner_loop_sees_takeover_while_the_agent_holds_a_key() {
    // Between brain messages nothing is in flight; a held key still makes the agent busy.
    let (mut c, mut brain, h) = drive_session();
    command(&mut brain, &mut c, json!([cmd("c1", "hold control")]));
    c.set_user_monitor(monitor(vec![vec![CLICK]]));
    assert_eq!(c.poll_user().unwrap(), Decision::Interrupt);
    assert_eq!(brain.expect("computer.input.nack")["released"], json!(["control"]));
    assert!(h.held.borrow().is_empty());
    // Nothing held, nothing in flight: a click is the user's own business.
    c.set_user_monitor(monitor(vec![vec![CLICK]]));
    assert_eq!(c.poll_user().unwrap(), Decision::Ignore);
}

#[test]
fn background_mode_never_takes_over_but_esc_twice_still_stops() {
    let (mut c, mut brain, h) = session(Mode::Background, true);
    c.capture_once().unwrap();
    while !brain.idle() {}
    c.set_user_monitor(monitor(vec![vec![], vec![CLICK], vec![CLICK]]));
    let bg = |id: &str, line: &str| json!({"cmd_id": id, "line": line, "frame_seq": 1, "mode": "background"});
    let r = command(
        &mut brain,
        &mut c,
        json!([bg("c1", "click 10 10"), bg("c2", "click 20 20")]),
    );
    assert!(
        r.iter().all(|r| r["ok"] == json!(true)),
        "the user keeps working elsewhere: {r:?}"
    );
    assert_eq!(h.posted.borrow().len(), 6);
    c.set_user_monitor(monitor(vec![vec![esc(2.0), esc(2.2)]]));
    assert_eq!(c.poll_user().unwrap(), Decision::KillAll);
    assert!(c.stopped());
}

#[test]
fn a_failed_post_releases_and_so_do_release_all_and_exit() {
    let (mut c, mut brain, h) = drive_session();
    // Windows cuts the post short after the first event of `press control+c`.
    *h.fail_after.borrow_mut() = Some(1);
    let r = command(&mut brain, &mut c, json!([cmd("c1", "press control+c")]));
    assert_eq!(r[0]["ok"], json!(false));
    assert!(h.held.borrow().is_empty(), "control was let go");
    assert!(
        h.released.borrow().contains(&vec!["control".to_string()]),
        "{:?}",
        h.released.borrow()
    );
    assert_eq!(h.posted.borrow().last().unwrap().1.to_string(), "key_up control");
    // `release all` lets go of everything.
    command(&mut brain, &mut c, json!([cmd("c2", "hold shift")]));
    let r = command(&mut brain, &mut c, json!([cmd("c3", "release all")]));
    assert_eq!(r[0]["observed"]["released"], json!(["shift"]));
    // Exit (or an error unwinding the client) lets go too.
    command(&mut brain, &mut c, json!([cmd("c4", "hold option")]));
    drop(c);
    assert_eq!(h.released.borrow().last().unwrap(), &vec!["option".to_string()]);
    assert!(h.held.borrow().is_empty());
}

#[test]
fn open_is_planned_in_dry_run_and_never_leaves_the_target() {
    let open = |name: &str, mode: &str| json!([{"cmd_id": "c1", "line": format!("open \"{name}\""), "frame_seq": 1, "mode": mode}]);
    let (mut c, mut brain, _) = session(Mode::DryRun, false);
    let r = command(&mut brain, &mut c, open("Notepad", "dry-run"));
    assert_eq!(r[0]["observed"], json!({"via": "dry-run", "planned": ["open"]}));
    let (mut c, mut brain, h) = session(Mode::Background, true);
    let r = command(&mut brain, &mut c, open("Notepad", "background"));
    assert_eq!(r[0]["error"], json!("off_target_app"));
    let r = command(&mut brain, &mut c, open("fixtureapp.exe", "background"));
    assert_eq!(
        r[0]["error"],
        json!("bad_command: this client cannot open apps or folders yet")
    );
    assert!(h.posted.borrow().is_empty() && h.opened.borrow().is_empty());
}

#[test]
fn open_starts_an_app_in_drive_mode_and_says_which() {
    let (mut c, mut brain, h) = drive_session();
    let r = command(
        &mut brain,
        &mut c,
        json!([cmd("c1", "open \"Notepad\""), cmd("c2", "open \"Missing\"")]),
    );
    assert_eq!(r[0]["observed"], json!({"open": "app", "opened_app": "Notepad"}));
    assert_eq!(r[1]["error"], json!("open_not_found"));
    assert_eq!(*h.opened.borrow(), ["Notepad", "Missing"]);
}

#[test]
fn client_state_never_names_another_app() {
    let (mut c, mut brain, _) = session(Mode::DryRun, true);
    let other = TargetBinding { pid: 7, start_time: 7 };
    c.send_state(vec![], Point { x: 1.0, y: 2.0 }, Some(other)).unwrap();
    assert_eq!(brain.expect("client.state")["frontmost_app"], Value::Null);
    c.send_state(vec![], Point { x: 1.0, y: 2.0 }, Some(APP)).unwrap();
    assert_eq!(brain.expect("client.state")["frontmost_app"], json!("FixtureApp"));
}

#[test]
fn a_wait_holds_back_later_commands_and_the_session_stays_responsive() {
    let (mut c, mut brain, _) = session(Mode::DryRun, false);
    let ids = |v: Value| -> Vec<Value> {
        let results = v["results"].as_array().unwrap();
        results.iter().map(|r| r["cmd_id"].clone()).collect()
    };
    let start = Instant::now();
    let line = |id: &str, line: &str| json!({"cmd_id": id, "line": line});
    brain.say(
        "computer.commands",
        json!({"cmds": [line("c1", "say \"a\""), line("c2", "wait 150"), line("c3", "say \"b\"")]}),
    );
    c.pump(T).unwrap();
    assert_eq!(ids(brain.expect("computer.command.results")), ["c1"]);
    // Frames, queries and more commands are handled while it waits.
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    brain.expect("media.frame.meta");
    brain.say("ax.query", json!({"query_id": "q1"}));
    c.pump(T).unwrap();
    brain.expect("ax.result");
    brain.say("computer.commands", json!({"cmds": [line("c4", "say \"c\"")]}));
    c.pump(T).unwrap();
    assert!(brain.idle(), "c4 keeps its place in the queue");
    while c.results.len() < 4 {
        c.pump(Duration::from_secs(5)).unwrap(); // returns when the wait is over, not after 5 s
    }
    let took = start.elapsed();
    assert!(
        took >= Duration::from_millis(150) && took < Duration::from_secs(3),
        "{took:?}"
    );
    assert_eq!(ids(brain.expect("computer.command.results")), ["c2", "c3", "c4"]);
}

#[test]
fn stop_cuts_a_wait_short_and_drops_what_follows() {
    let batch = json!({"cmds": [cmd("c1", "hold shift"), cmd("c2", "wait 60"), cmd("c3", "press a")]});
    let (mut c, mut brain, h) = drive_session();
    brain.say("computer.commands", batch.clone());
    c.pump(T).unwrap();
    brain.expect("computer.command.results");
    assert_eq!(c.on_user_event(CLICK).unwrap(), Decision::Interrupt);
    assert_eq!(
        brain.expect("computer.input.nack"),
        json!({"scope": "user-input", "cmd_ids": ["c2", "c3"], "released": ["shift"]})
    );
    let refused = brain.expect("computer.command.results")["results"].clone();
    assert_eq!(refused[1]["error"], json!("bad_command: interrupted by the user"));

    // The brain ends the task: nothing is sent back, and Shift comes up.
    brain.say("computer.commands", batch);
    c.pump(T).unwrap();
    brain.expect("computer.command.results");
    brain.say("computer.label.updated", json!({"label": "Paused"}));
    std::thread::sleep(Duration::from_millis(80)); // the wait is over too, but the task ended first
    c.pump(T).unwrap();
    c.pump(Duration::ZERO).unwrap();
    assert!(brain.idle());
    let posted: Vec<String> = h.posted.borrow().iter().map(|(_, e)| e.to_string()).collect();
    let once = ["key_down shift", "key_up shift"];
    assert_eq!(posted, [once, once].concat(), "never `press a`");
}

/// Accept a move between refusals. Leave input classification to the session.
struct OffTargetInput {
    inner: Box<dyn Input>,
    error: &'static str,
}

impl Input for OffTargetInput {
    fn name(&self) -> &'static str {
        self.inner.name()
    }

    fn post(
        &mut self,
        events: &[PlannedEvent],
        mode: Mode,
        target: Option<TargetBinding>,
    ) -> Result<&'static str, String> {
        if matches!(events, [PlannedEvent::MouseMove { .. }]) {
            self.inner.post(events, mode, target)
        } else {
            Err(self.error.into())
        }
    }

    fn release_all(&mut self) -> Result<Vec<String>, String> {
        self.inner.release_all()
    }
}

fn off_target_session(client: &str, mode: Mode, error: &'static str) -> (Client<MemTransport>, Brain, FakeHandles) {
    let (client_end, brain_end) = mem_pair();
    let (mut backends, h) = fakes::backends(Some(APP));
    backends.input = Box::new(OffTargetInput {
        inner: backends.input,
        error,
    });
    let mut cfg = ClientConfig::new(client);
    cfg.mode = mode;
    cfg.drive_consent = mode == Mode::Drive;
    cfg.scope = CaptureScope::Private {
        display: 1,
        binding: APP,
        name: "FixtureApp".into(),
    };
    let mut brain = Brain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "glider/0.2"}));
    let mut c = Client::new(cfg, client_end, backends);
    c.start(T).unwrap();
    brain.expect("session.create");
    assert!(c.capture_once().unwrap());
    while !brain.idle() {}
    (c, brain, h)
}

#[test]
fn background_off_target_window_refusals_get_distinct_local_hints() {
    let (mut c, mut brain, h) = off_target_session("glider-windows/0.1", Mode::Background, "off_target_window");
    let bg = |id: &str, line: &str| json!({"cmd_id": id, "line": line, "frame_seq": 1, "mode": "background"});
    let r = command(
        &mut brain,
        &mut c,
        json!([
            bg("p1", "click 10 20"),
            bg("ok", "move 30 40"),
            bg("k1", r#"type "search words""#),
            bg("k2", "press return"),
            bg("p2", "scroll 20 30 0 1"),
        ]),
    );
    assert_eq!(r.len(), 5);
    for (res, id) in r.iter().zip(["p1", "ok", "k1", "k2", "p2"]) {
        assert_eq!(res["cmd_id"], id);
        assert_eq!(res["ok"], id == "ok");
        if id == "ok" {
            assert_eq!(res["observed"]["via"], "pid-events");
        } else {
            assert_eq!(res["error"], "off_target_window");
            assert!(res.get("observed").is_none());
        }
    }
    let pointer = "Background pointer input refused. Check that the requested point is inside the target window and unobstructed.";
    let keyboard = "Background keyboard/text input refused. Check that the target window is still open and the intended field is selected.";
    assert_eq!(
        c.refusal_hints().collect::<Vec<_>>(),
        [
            format!("p1: {pointer}"),
            format!("k1: {keyboard}"),
            format!("k2: {keyboard}"),
            format!("p2: {pointer}")
        ]
    );
    assert!(c.log.is_empty() && c.said.is_empty());
    assert_eq!(h.posted.borrow().len(), 1);
    assert_eq!(h.released.borrow().len(), 4);
}

#[test]
fn off_target_window_hints_stay_gated_to_exact_windows_background_post_failures() {
    let windows = "glider-windows/0.1";
    for (client, mode, error) in [
        ("glider-linux/0.1", Mode::Background, "off_target_window"),
        (windows, Mode::Drive, "off_target_window"),
        (
            windows,
            Mode::Background,
            "off_target_window: the target app is not in front",
        ),
        (windows, Mode::Background, "input: blocked part way (fake)"),
    ] {
        let (mut c, mut brain, _) = off_target_session(client, mode, error);
        let r = command(
            &mut brain,
            &mut c,
            json!([{"cmd_id": "c1", "line": "click 10 10", "frame_seq": 1}]),
        );
        assert_eq!(r[0]["error"], error);
        assert!(c.refusal_hints().next().is_none());
    }

    let (mut c, mut brain, _) = off_target_session(windows, Mode::Background, "off_target_window");
    let r = command(
        &mut brain,
        &mut c,
        json!([
            {"cmd_id": "c1", "line": "click 10 10", "frame_seq": 99},
            {"cmd_id": "c2", "line": "press #1", "frame_seq": 1, "element": {"table": "t9", "n": 1}},
        ]),
    );
    assert_eq!(r[0]["error"], "no_frame_mapping");
    assert_eq!(r[1]["error"], "stale_target");
    assert!(c.refusal_hints().next().is_none());

    c.cfg.scope = CaptureScope::FullScreen { display: 1 };
    let r = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "c3", "line": "press return", "frame_seq": 1}]),
    );
    assert_eq!(r[0]["error"], "no_target_app");
    assert!(c.refusal_hints().next().is_none());
}

/// An accessibility backend that names a focus (as UI Automation does on
/// Windows) and has no elements.
struct FocusAx(Option<brain::AxFocus>);

impl glider_client_core::backend::Accessibility for FocusAx {
    fn tree(&mut self, _: TargetBinding, _: [f64; 4], _: [u32; 2]) -> Result<Vec<AxNode>, String> {
        Ok(Vec::new())
    }
    fn act(&mut self, _: TargetBinding, _: &AxElement, _: &AxAction) -> Result<&'static str, String> {
        Err("not in this test".into())
    }
    fn focus(&mut self, _: TargetBinding) -> Result<Option<brain::AxFocus>, String> {
        Ok(self.0.clone())
    }
    fn focus_front(&mut self) -> Result<Option<brain::AxFocus>, String> {
        Ok(self.0.clone())
    }
}

#[test]
fn full_screen_drive_frames_carry_the_front_apps_focus_and_other_modes_none() {
    let focus_states = |mode: Mode| {
        let (client_end, brain_end) = mem_pair();
        let (mut backends, _h) = fakes::backends(None);
        backends.ax = Box::new(FocusAx(Some(brain::AxFocus {
            role: "document".into(),
            title: "Text editor".into(),
            context: None,
            after_cmd: None,
        })));
        let mut cfg = ClientConfig::new("glider-test/0.1");
        cfg.mode = mode;
        cfg.drive_consent = mode == Mode::Drive;
        let mut brain = Brain(brain_end);
        brain.say("session.created", json!({"session": "s_1", "brain": "glider/0.2"}));
        let mut c = Client::new(cfg, client_end, backends);
        c.start(Duration::from_secs(1)).unwrap();
        brain.expect("session.create");
        assert!(c.capture_once().unwrap());
        drain(&mut brain)
            .into_iter()
            .filter(|(k, _)| k == "client.state")
            .map(|(_, d)| d["ax_focus"].clone())
            .collect::<Vec<_>>()
    };
    assert_eq!(
        focus_states(Mode::Drive),
        [json!({"role": "document", "title": "Text editor"})],
        "full-screen Drive names the front app's focus"
    );
    assert!(
        focus_states(Mode::DryRun).is_empty(),
        "nothing acts in full-screen dry-run"
    );
}

/// Every event the client sends until it goes quiet.
fn drain(brain: &mut Brain) -> Vec<(String, Value)> {
    let mut out = Vec::new();
    while let Some(m) = brain.0.recv(Duration::from_millis(20)).unwrap() {
        if let Incoming::Text(t) = m {
            let v: Value = serde_json::from_str(&t).unwrap();
            out.push((v["type"].as_str().unwrap().to_string(), v["data"].clone()));
        }
    }
    out
}

#[test]
fn private_frames_carry_the_targets_focus_for_the_safety_gate() {
    let (client_end, brain_end) = mem_pair();
    let (mut backends, _h) = fakes::backends(Some(APP));
    let editor = brain::AxFocus {
        role: "document".into(),
        title: "Text editor".into(),
        context: None,
        after_cmd: None,
    };
    backends.ax = Box::new(FocusAx(Some(editor)));
    let mut cfg = ClientConfig::new("glider-test/0.1");
    cfg.mode = Mode::Background;
    cfg.scope = CaptureScope::Private {
        display: 1,
        binding: APP,
        name: "FixtureApp".into(),
    };
    let mut brain = Brain(brain_end);
    brain.say("session.created", json!({"session": "s_1", "brain": "glider/0.2"}));
    let mut c = Client::new(cfg, client_end, backends);
    c.start(Duration::from_secs(1)).unwrap();
    brain.expect("session.create");

    assert!(c.capture_once().unwrap());
    let states: Vec<Value> = drain(&mut brain)
        .into_iter()
        .filter(|(k, _)| k == "client.state")
        .map(|(_, d)| d)
        .collect();
    assert_eq!(states.len(), 1, "one report per frame: {states:?}");
    assert_eq!(
        states[0]["ax_focus"],
        json!({"role": "document", "title": "Text editor"})
    );
    assert_eq!(
        states[0]["frontmost_app"],
        Value::Null,
        "the fake input knows no front app"
    );

    // After a command, the report names it, so the brain can tell it is fresh.
    command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "c_000000000001", "line": "wait 0", "frame_seq": 1}]),
    );
    assert!(c.capture_once().unwrap());
    let state = drain(&mut brain)
        .into_iter()
        .find(|(k, _)| k == "client.state")
        .unwrap()
        .1;
    assert_eq!(state["ax_focus"]["after_cmd"], json!("c_000000000001"));
}

#[test]
fn a_confirmer_answers_for_the_user_and_never_after_escape_twice() {
    use std::cell::RefCell;
    use std::rc::Rc;

    let (mut c, mut brain, _h) = session(Mode::Background, true);
    let asked = Rc::new(RefCell::new(Vec::<String>::new()));
    let seen = asked.clone();
    // The user says yes to the first question and no to the second.
    let mut answers = vec![true, false].into_iter();
    c.set_confirmer(Box::new(move |r: &ConfirmRequest| {
        seen.borrow_mut().push(r.summary.clone());
        answers.next().unwrap_or(true)
    }));
    let ask = |brain: &mut Brain, c: &mut Client<MemTransport>, id: &str| {
        brain.say(
            "confirm.request",
            json!({"confirm_id": id, "cmd_id": null, "summary": format!("press return ({id})"), "countdown_s": 60}),
        );
        c.pump(T).unwrap();
        brain.expect("confirm.reply")["approved"].clone()
    };
    assert_eq!(ask(&mut brain, &mut c, "k1"), json!(true));
    assert_eq!(ask(&mut brain, &mut c, "k2"), json!(false));

    // Esc twice: every later confirmation is a no, and the user is not asked.
    let esc = UserEvent {
        kind: UserEventKind::KeyDown { escape: true },
        tag: 0,
        t: 1.0,
    };
    let mut once = Some(vec![esc, esc]);
    c.set_user_monitor(Box::new(move || once.take().unwrap_or_default()));
    assert_eq!(c.poll_user().unwrap(), Decision::KillAll);
    while !brain.idle() {} // the stop's own events
    assert_eq!(ask(&mut brain, &mut c, "k3"), json!(false));
    assert_eq!(*asked.borrow(), vec!["press return (k1)", "press return (k2)"]);
}
