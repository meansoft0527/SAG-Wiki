/// Flatpak supplies the application libraries and isolates process IDs from
/// other launches. Never use its executables directly on the host system.
pub fn is_flatpak() -> bool {
    cfg!(target_os = "linux")
        && std::env::var("FLATPAK_ID").as_deref() == Ok("com.sag.desktop")
        && std::path::Path::new("/.flatpak-info").is_file()
}
