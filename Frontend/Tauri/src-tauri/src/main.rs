#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::fs;
use std::path::PathBuf;

fn resolve_config_path(app: &tauri::AppHandle) -> Result<PathBuf, String> {
    let path = app
        .path_resolver()
        .app_data_dir()
        .ok_or_else(|| "Unable to resolve app data directory".to_string())?
        .join("app_config.json");
    Ok(path)
}

#[tauri::command]
fn get_app_config_path(app: tauri::AppHandle) -> Result<String, String> {
    let path = resolve_config_path(&app)?;
    Ok(path.to_string_lossy().to_string())
}

#[tauri::command]
fn read_app_config(app: tauri::AppHandle) -> Result<String, String> {
    let path = resolve_config_path(&app)?;
    if !path.exists() {
        return Ok(String::new());
    }
    fs::read_to_string(path).map_err(|err| format!("Failed to read app config: {err}"))
}

#[tauri::command]
fn write_app_config(app: tauri::AppHandle, json: String) -> Result<String, String> {
    let path = resolve_config_path(&app)?;
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent)
            .map_err(|err| format!("Failed to create app config directory: {err}"))?;
    }
    fs::write(&path, json).map_err(|err| format!("Failed to write app config: {err}"))?;
    Ok(path.to_string_lossy().to_string())
}

fn main() {
    tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![
            get_app_config_path,
            read_app_config,
            write_app_config
        ])
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}

