// Tauri v2 desktop overlay host for J.A.R.V.I.S. 3D Holographic HUD.
// Provides global hotkeys (Alt+Space push-to-talk, Ctrl+Shift+M mute, Alt+Shift+C click-through)
// and a Windows 11 system tray controller.

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

// Hint NVIDIA Optimus / Windows hybrid graphics to route this host onto the discrete RTX GPU.
#[cfg(target_os = "windows")]
#[no_mangle]
pub static NvOptimusEnablement: u32 = 1;

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use tauri::{
    menu::{Menu, MenuItem},
    tray::TrayIconBuilder,
    Emitter, Manager,
};
use tauri_plugin_global_shortcut::{Code, GlobalShortcutExt, Modifiers, Shortcut, ShortcutState};

fn main() {
    let click_through = Arc::new(AtomicBool::new(false));

    tauri::Builder::default()
        .plugin(
            tauri_plugin_global_shortcut::Builder::new()
                .with_handler({
                    let click_through = Arc::clone(&click_through);
                    move |app, shortcut, event| {
                        if event.state() != ShortcutState::Pressed {
                            return;
                        }
                        let Some(window) = app.get_webview_window("main") else {
                            return;
                        };

                        let alt_space =
                            Shortcut::new(Some(Modifiers::ALT), Code::Space);
                        let ctrl_shift_m = Shortcut::new(
                            Some(Modifiers::CONTROL | Modifiers::SHIFT),
                            Code::KeyM,
                        );
                        let alt_shift_c = Shortcut::new(
                            Some(Modifiers::ALT | Modifiers::SHIFT),
                            Code::KeyC,
                        );

                        if shortcut == &alt_space {
                            let _ = window.show();
                            let _ = window.set_focus();
                            let _ = window.eval(
                                "window.dispatchEvent(new CustomEvent('jarvis:trigger-listen'));",
                            );
                        } else if shortcut == &ctrl_shift_m {
                            let _ = window.eval(
                                "window.dispatchEvent(new CustomEvent('jarvis:toggle-mute'));",
                            );
                        } else if shortcut == &alt_shift_c {
                            let next = !click_through.load(Ordering::SeqCst);
                            click_through.store(next, Ordering::SeqCst);
                            let _ = window.set_ignore_cursor_events(next);
                            let _ = app.emit("jarvis:click-through-changed", next);
                        }
                    }
                })
                .build(),
        )
        .setup({
            let click_through = Arc::clone(&click_through);
            move |app| {
                // Register global shortcuts
                let gs = app.global_shortcut();
                let _ = gs.register(Shortcut::new(Some(Modifiers::ALT), Code::Space));
                let _ = gs.register(Shortcut::new(
                    Some(Modifiers::CONTROL | Modifiers::SHIFT),
                    Code::KeyM,
                ));
                let _ = gs.register(Shortcut::new(
                    Some(Modifiers::ALT | Modifiers::SHIFT),
                    Code::KeyC,
                ));

                // System Tray Menu
                let toggle_item =
                    MenuItem::with_id(app, "toggle_hud", "Show / Hide HUD", true, None::<&str>)?;
                let click_item = MenuItem::with_id(
                    app,
                    "toggle_click_through",
                    "Toggle Click-Through (Alt+Shift+C)",
                    true,
                    None::<&str>,
                )?;
                let quit_item =
                    MenuItem::with_id(app, "quit", "Quit J.A.R.V.I.S. HUD", true, None::<&str>)?;
                let menu = Menu::with_items(app, &[&toggle_item, &click_item, &quit_item])?;

                let mut tray_builder = TrayIconBuilder::new().menu(&menu).on_menu_event({
                    let click_through = Arc::clone(&click_through);
                    move |app, event| match event.id.as_ref() {
                        "toggle_hud" => {
                            if let Some(window) = app.get_webview_window("main") {
                                if window.is_visible().unwrap_or(false) {
                                    let _ = window.hide();
                                } else {
                                    let _ = window.show();
                                    let _ = window.set_focus();
                                }
                            }
                        }
                        "toggle_click_through" => {
                            if let Some(window) = app.get_webview_window("main") {
                                let next = !click_through.load(Ordering::SeqCst);
                                click_through.store(next, Ordering::SeqCst);
                                let _ = window.set_ignore_cursor_events(next);
                            }
                        }
                        "quit" => {
                            app.exit(0);
                        }
                        _ => {}
                    }
                });

                if let Some(default_icon) = app.default_window_icon() {
                    tray_builder = tray_builder.icon(default_icon.clone());
                }
                let _tray = tray_builder.build(app)?;
                Ok(())
            }
        })
        .run(tauri::generate_context!())
        .expect("error while running J.A.R.V.I.S. Tauri HUD application");
}
