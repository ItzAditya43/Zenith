// Zenith desktop shell (Tauri v2).
//
// Responsibilities:
//   1. Spawn the frozen Python backend (PyInstaller sidecar) on startup,
//      pointing it at the platform's app-data directory so conversations
//      persist across restarts exactly like the Docker deployment.
//   2. Show the window, which loads the built frontend; the frontend talks to
//      the sidecar at http://127.0.0.1:8420 (its default VITE_API_BASE).
//   3. Kill the backend when the app quits so no orphan process lingers.
//   4. System tray icon (Show/Hide, Quit) so the app can live in the
//      background instead of only existing as a taskbar window.
//   5. A global hotkey (Ctrl/Cmd+Shift+Z) that toggles the main window's
//      visibility from anywhere on the OS — "summon Zenith" without
//      alt-tabbing to find it.
//   6. Auto-update: checks GitHub Releases quietly at startup and from the
//      tray's "Check for Updates…". When there's a new version it asks;
//      on yes it downloads, verifies the signature, installs and restarts.
//   7. The desktop popout (Quickbar) — see create_quickbar().
//   8. The companion: a small always-on-top character that can be used from
//      any app — see companion_show(). While it's on, closing the main
//      window only hides it, so the companion and background tasks go on.
//   9. One instance: starting Zenith again brings the running one forward.

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use tauri::menu::{Menu, MenuItem};
use tauri::tray::TrayIconBuilder;
use tauri::{Manager, WebviewUrl, WebviewWindowBuilder};
use tauri_plugin_dialog::{DialogExt, MessageDialogButtons};
use tauri_plugin_global_shortcut::{GlobalShortcutExt, Shortcut, ShortcutState};
use tauri_plugin_opener::OpenerExt;
use tauri_plugin_shell::process::CommandChild;
use tauri_plugin_shell::ShellExt;
use tauri_plugin_updater::UpdaterExt;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;

// Holds the running backend child so we can kill it on exit.
struct Backend(Mutex<Option<CommandChild>>);

// User-initiated, read-only screenshot capture for the composer's
// "attach screenshot" button (ScreenshotButton.jsx). Captures the primary
// screen and returns it as a base64 PNG data URL — no temp file to clean up,
// no synthetic input, nothing automated or hidden. This is deliberately NOT
// the OS-level "computer-use" surface rejected in docs/NOT_BUILT.md: it only
// fires on an explicit user click and never simulates mouse/keyboard input.
#[tauri::command]
fn capture_screenshot() -> Result<String, String> {
    use screenshots::Screen;

    let screens = Screen::all().map_err(|e| format!("couldn't list screens: {e}"))?;
    let screen = screens
        .into_iter()
        .next()
        .ok_or_else(|| "no screen found to capture".to_string())?;

    let image = screen
        .capture()
        .map_err(|e| format!("screen capture failed: {e}"))?;

    let mut png_bytes: Vec<u8> = Vec::new();
    {
        let mut cursor = std::io::Cursor::new(&mut png_bytes);
        image
            .write_to(&mut cursor, screenshots::image::ImageFormat::Png)
            .map_err(|e| format!("couldn't encode screenshot as PNG: {e}"))?;
    }

    use base64::Engine;
    let encoded = base64::engine::general_purpose::STANDARD.encode(&png_bytes);
    Ok(format!("data:image/png;base64,{encoded}"))
}

fn toggle_main_window(app: &tauri::AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let visible = window.is_visible().unwrap_or(false);
        if visible {
            let _ = window.hide();
        } else {
            let _ = window.show();
            let _ = window.set_focus();
        }
    }
}

// The desktop popout (frontend route #/quickbar). On Hyprland it's created
// visible and a window rule parks it on the `special:zenith` workspace, so
// Super+Space (togglespecialworkspace zenith) shows and hides it instantly
// with no process spawn. Elsewhere it starts hidden and Ctrl+Alt+Space
// toggles it.
fn on_hyprland() -> bool {
    std::env::var("HYPRLAND_INSTANCE_SIGNATURE").is_ok()
}

fn create_quickbar(app: &tauri::AppHandle) -> tauri::Result<()> {
    if app.get_webview_window("quickbar").is_some() {
        return Ok(());
    }
    let builder = WebviewWindowBuilder::new(app, "quickbar", WebviewUrl::App("index.html#/quickbar".into()))
        .title("Zenith Quickbar")
        .inner_size(760.0, 460.0)
        .decorations(false)
        .always_on_top(true)
        .skip_taskbar(true)
        .resizable(false)
        .center()
        .visible(on_hyprland());
    // Transparent windows on macOS need Tauri's private-API feature (which
    // also bars the App Store); there the popout simply has a solid background.
    #[cfg(not(target_os = "macos"))]
    let builder = builder.transparent(true);
    builder.build()?;
    Ok(())
}

fn toggle_quickbar(app: &tauri::AppHandle) {
    if create_quickbar(app).is_err() {
        return;
    }
    if let Some(w) = app.get_webview_window("quickbar") {
        if w.is_visible().unwrap_or(false) {
            let _ = w.hide();
        } else {
            let _ = w.show();
            let _ = w.set_focus();
        }
    }
}

// --- Companion (frontend route #/companion) ---------------------------------

const COMPANION: &str = "companion";

// Whether the companion is on, so closing the main window knows to hide.
struct CompanionOn(AtomicBool);

fn show_main(app: &tauri::AppHandle) {
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.show();
        let _ = w.unminimize();
        let _ = w.set_focus();
    }
}

/// Turn the floating companion on or off (Settings → Companion, and once at
/// startup from the saved setting).
#[tauri::command]
async fn companion_show(app: tauri::AppHandle, on: bool) -> Result<(), String> {
    app.state::<CompanionOn>().0.store(on, Ordering::Relaxed);
    let open = app.get_webview_window(COMPANION);
    if !on {
        if let Some(w) = open {
            w.destroy().map_err(|e| e.to_string())?;
        }
        return Ok(());
    }
    if open.is_some() {
        return Ok(());
    }
    let builder = WebviewWindowBuilder::new(&app, COMPANION, WebviewUrl::App("index.html#/companion".into()))
        .title("Zenith Companion")
        .inner_size(128.0, 136.0)
        // Fixed size through limits, not resizable(false): GTK gives
        // unresizable windows its own 200x200 minimum, which would leave an
        // invisible border that swallows clicks.
        .min_inner_size(128.0, 136.0)
        .max_inner_size(128.0, 136.0)
        .decorations(false)
        .shadow(false)
        .always_on_top(true)
        .visible_on_all_workspaces(true)
        .skip_taskbar(true)
        .focused(false);
    #[cfg(not(target_os = "macos"))]
    let builder = builder.transparent(true);
    builder.build().map_err(|e| e.to_string())?;
    Ok(())
}

/// Resize the companion keeping its bottom-right corner where it is, so the
/// panel grows out of the character. `right`/`bottom` move that corner
/// (remembered from the last time it was dragged); without them and without
/// a position yet, it goes to the corner of the screen. Always kept on screen.
#[tauri::command]
fn companion_frame(window: tauri::WebviewWindow, width: f64, height: f64, right: Option<i32>, bottom: Option<i32>) -> Result<(), String> {
    if window.label() != COMPANION {
        return Err("only for the companion".into());
    }
    let err = |e: tauri::Error| e.to_string();
    let scale = window.scale_factor().map_err(err)?;
    let (w, h) = ((width.clamp(80.0, 600.0) * scale) as i32, (height.clamp(80.0, 800.0) * scale) as i32);
    let pos = window.outer_position().map_err(err)?;
    let size = window.outer_size().map_err(err)?;
    let mut r = right.unwrap_or(pos.x + size.width as i32);
    let mut b = bottom.unwrap_or(pos.y + size.height as i32);
    let screens = window.available_monitors().map_err(err)?;
    let holds = |x: i32, y: i32| {
        screens.iter().find(|m| {
            let (p, s) = (m.position(), m.size());
            x > p.x && x <= p.x + s.width as i32 && y > p.y && y <= p.y + s.height as i32
        })
    };
    // A remembered spot on a monitor that's gone: back to the corner.
    let screen = match holds(r, b).or(screens.first()) {
        Some(m) => m,
        None => return Err("no screen".into()),
    };
    let (p, s) = (screen.position(), screen.size());
    if holds(r, b).is_none() {
        r = p.x + s.width as i32 - 24;
        b = p.y + s.height as i32 - 24;
    }
    let x = (r - w).max(p.x);
    let y = (b - h).max(p.y);
    let new = tauri::PhysicalSize::new(w as u32, h as u32);
    window.set_min_size(None::<tauri::PhysicalSize<u32>>).map_err(err)?;
    window.set_max_size(None::<tauri::PhysicalSize<u32>>).map_err(err)?;
    window.set_size(new).map_err(err)?;
    window.set_min_size(Some(new)).map_err(err)?;
    window.set_max_size(Some(new)).map_err(err)?;
    window.set_position(tauri::PhysicalPosition::new(x, y)).map_err(err)?;
    Ok(())
}

/// The companion's "Open chat".
#[tauri::command]
fn open_main(app: tauri::AppHandle) {
    show_main(&app);
}

// Updates come from GitHub Releases (latest.json, signed with the key in
// DESKTOP.md). `interactive` = the tray item: say "up to date" or show the
// error. The quiet startup check only speaks up when there's an update.
// Installing asks first, then downloads, verifies the signature, replaces
// the app (the AppImage, MSI/NSIS installer or .app) and restarts.
fn check_for_updates(app: tauri::AppHandle, interactive: bool) {
    tauri::async_runtime::spawn(async move {
        let updater = match app.updater() {
            Ok(u) => u,
            Err(e) => {
                if interactive {
                    app.dialog().message(format!("Couldn't check for updates: {e}")).show(|_| {});
                }
                return;
            }
        };
        match updater.check().await {
            Ok(Some(update)) => {
                let version = update.version.clone();
                let notes = update.body.clone().unwrap_or_default();
                let summary: String = notes.lines().take(8).collect::<Vec<_>>().join("\n");
                let handle = app.clone();
                app.dialog()
                    .message(format!(
                        "Zenith {version} is available.\n\n{summary}\n\nInstall it now? Zenith restarts when it's done."
                    ))
                    .title("Update available")
                    .buttons(MessageDialogButtons::OkCancelCustom("Install and restart".into(), "Later".into()))
                    .show(move |install| {
                        if !install {
                            return;
                        }
                        tauri::async_runtime::spawn(async move {
                            match update.download_and_install(|_, _| {}, || {}).await {
                                Ok(()) => handle.restart(),
                                Err(e) => {
                                    handle
                                        .dialog()
                                        .message(format!("The update couldn't be installed: {e}\n\nYou can download it from the Releases page instead."))
                                        .title("Update failed")
                                        .show(|_| {});
                                    let _ = handle.opener().open_url(
                                        "https://github.com/ItzAditya43/Zenith/releases/latest",
                                        None::<&str>,
                                    );
                                }
                            }
                        });
                    });
            }
            Ok(None) => {
                if interactive {
                    app.dialog().message("You're on the latest version.").title("Up to date").show(|_| {});
                }
            }
            Err(e) => {
                if interactive {
                    app.dialog().message(format!("Couldn't check for updates: {e}")).show(|_| {});
                }
            }
        }
    });
}

/// Is this X server the one that shows windows on a Wayland desktop? It says
/// so with an XWAYLAND extension. Speaks just enough of the X protocol to ask.
#[cfg(target_os = "linux")]
fn is_xwayland(mut s: std::os::unix::net::UnixStream) -> std::io::Result<bool> {
    use std::io::{Read, Write};
    let limit = Some(std::time::Duration::from_secs(2));
    s.set_read_timeout(limit)?;
    s.set_write_timeout(limit)?;
    s.write_all(&[b'l', 0, 11, 0, 0, 0, 0, 0, 0, 0, 0, 0])?; // little-endian, protocol 11.0, no auth
    let mut head = [0u8; 8];
    s.read_exact(&mut head)?;
    if head[0] != 1 {
        return Ok(false); // refused
    }
    let mut rest = vec![0u8; u16::from_le_bytes([head[6], head[7]]) as usize * 4];
    s.read_exact(&mut rest)?;
    let name = b"XWAYLAND";
    let mut ask = vec![98, 0, 4, 0, name.len() as u8, 0, 0, 0]; // QueryExtension
    ask.extend_from_slice(name);
    s.write_all(&ask)?;
    let mut reply = [0u8; 32];
    s.read_exact(&mut reply)?;
    Ok(reply[0] == 1 && reply[8] == 1)
}

/// The AppImage asks GTK for X11. On a Wayland desktop that goes wrong in two
/// ways: the X server can't be reached (GTK panics), or DISPLAY leads to some
/// other one, such as a test tool's invisible Xvfb that took the number over
/// (the window opens where nobody can see it). Use Wayland in both cases.
#[cfg(target_os = "linux")]
fn use_wayland_if_x11_is_gone() {
    use std::os::unix::net::UnixStream;
    if std::env::var("GDK_BACKEND").as_deref() != Ok("x11") || std::env::var_os("WAYLAND_DISPLAY").is_none() {
        return;
    }
    let display = std::env::var("DISPLAY").unwrap_or_default();
    // Only plain local displays (":1", ":1.0"); anything else is left alone.
    let number = match display.strip_prefix(':').and_then(|d| d.split('.').next()) {
        Some(n) if !n.is_empty() && n.bytes().all(|b| b.is_ascii_digit()) => n,
        _ => return,
    };
    let usable = UnixStream::connect(format!("/tmp/.X11-unix/X{number}")).and_then(is_xwayland).unwrap_or(false);
    if !usable {
        eprintln!("zenith: X display {display} isn't this desktop's; using Wayland.");
        std::env::set_var("GDK_BACKEND", "wayland");
    }
}

fn main() {
    #[cfg(target_os = "linux")]
    use_wayland_if_x11_is_gone(); // before GTK or any thread starts
    tauri::Builder::default()
        // First, so a second start hands over before doing anything else.
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| show_main(app)))
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_global_shortcut::Builder::new().build())
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .plugin(tauri_plugin_opener::init())
        .manage(Backend(Mutex::new(None)))
        .manage(CompanionOn(AtomicBool::new(false)))
        .invoke_handler(tauri::generate_handler![capture_screenshot, companion_show, companion_frame, open_main])
        .setup(|app| {
            #[cfg(target_os = "linux")]
            if let Some(w) = app.get_webview_window("main") {
                let _ = w.with_webview(|wv| {
                    use webkit2gtk::{PermissionRequestExt, SettingsExt, WebViewExt};
                    let view = wv.inner();
                    if let Some(settings) = view.settings() {
                        settings.set_enable_media_stream(true);
                        settings.set_enable_mediasource(true);
                    }
                    // Only the app's own pages load here, so grant mic requests;
                    // the OS still decides whether a device is available.
                    view.connect_permission_request(|_, req| {
                        req.allow();
                        true
                    });
                });
            }
            // App-data dir: ~/Library/Application Support/dev.zenith.desktop (macOS),
            // %APPDATA%/dev.zenith.desktop (Windows), ~/.local/share/dev.zenith.desktop (Linux).
            let data_dir = app
                .path()
                .app_data_dir()
                .expect("no app data dir")
                .to_string_lossy()
                .to_string();

            let sidecar = app
                .shell()
                .sidecar("zenith-backend")
                .expect("zenith-backend sidecar missing")
                .env("ZENITH_DATA_DIR", data_dir)
                .env("ZENITH_PORT", "8420")
                .env("ZENITH_BIND", "127.0.0.1")
                // So the backend stops too if the app is killed or crashes.
                .env("ZENITH_PARENT_PID", std::process::id().to_string());

            let (_rx, child) = sidecar.spawn().expect("failed to start backend");
            app.state::<Backend>().0.lock().unwrap().replace(child);

            // --- System tray ---
            let show_item = MenuItem::with_id(app, "show", "Show Zenith", true, None::<&str>)?;
            let update_item = MenuItem::with_id(app, "check_update", "Check for Updates…", true, None::<&str>)?;
            let quit_item = MenuItem::with_id(app, "quit", "Quit", true, None::<&str>)?;
            let tray_menu = Menu::with_items(app, &[&show_item, &update_item, &quit_item])?;

            TrayIconBuilder::new()
                .icon(app.default_window_icon().unwrap().clone())
                .menu(&tray_menu)
                .show_menu_on_left_click(true)
                .on_menu_event(|app, event| match event.id.as_ref() {
                    "show" => toggle_main_window(app),
                    "check_update" => check_for_updates(app.clone(), true),
                    "quit" => app.exit(0),
                    _ => {}
                })
                .build(app)?;

            // --- Quiet update check shortly after start ---
            let upd_handle = app.handle().clone();
            std::thread::spawn(move || {
                std::thread::sleep(std::time::Duration::from_secs(20));
                check_for_updates(upd_handle, false);
            });

            // --- Desktop popout ---
            create_quickbar(app.handle())?;
            if !on_hyprland() {
                let qb_shortcut: Shortcut = "CmdOrCtrl+Alt+Space".parse().expect("invalid shortcut spec");
                let qb_handle = app.handle().clone();
                app.global_shortcut().on_shortcut(qb_shortcut, move |_app, _shortcut, event| {
                    if event.state() == ShortcutState::Pressed {
                        toggle_quickbar(&qb_handle);
                    }
                })?;
            }

            // --- Global hotkey: Ctrl/Cmd+Shift+Z toggles the window ---
            let shortcut: Shortcut = "CmdOrCtrl+Shift+Z".parse().expect("invalid shortcut spec");
            let app_handle = app.handle().clone();
            app.global_shortcut().on_shortcut(shortcut, move |_app, _shortcut, event| {
                if event.state() == ShortcutState::Pressed {
                    toggle_main_window(&app_handle);
                }
            })?;

            Ok(())
        })
        .on_window_event(|window, event| {
            // Only the main window decides: closing it quits, or hides it
            // while the companion is on. (Closing any window used to stop
            // the backend.)
            if window.label() != "main" {
                return;
            }
            if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                if window.state::<CompanionOn>().0.load(Ordering::Relaxed) {
                    api.prevent_close();
                    let _ = window.hide();
                } else {
                    window.app_handle().exit(0);
                }
            }
        })
        .build(tauri::generate_context!())
        .expect("error while starting Zenith")
        .run(|app, event| {
            if let tauri::RunEvent::Exit = event {
                if let Some(child) = app.state::<Backend>().0.lock().unwrap().take() {
                    let _ = child.kill();
                }
            }
        });
}
