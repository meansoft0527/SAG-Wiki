use crate::types::{ModelAuthMode, ModelConfig, Settings};
use anyhow::{Context, Result};
use std::path::Path;
#[cfg(any(windows, target_os = "linux", test))]
use std::path::PathBuf;
use tokio_util::sync::CancellationToken;

const URL: &str = "http://127.0.0.1:0/v1/systemone";
const MODEL: &str = "bge-reranker-v2-m3";

pub(crate) fn selected(config: &ModelConfig) -> bool {
    config.url == URL && config.model == MODEL
}

pub(crate) fn local_bge(config: &ModelConfig) -> bool {
    config.model == MODEL && reqwest::Url::parse(&config.url).is_ok_and(|url| {
        matches!(url.scheme(), "http" | "https") && url.host_str().is_some_and(|host|
            host.trim_matches(['[', ']']).parse::<std::net::IpAddr>().is_ok_and(|ip| ip.is_loopback()))
    })
}

pub(crate) fn apply_defaults(settings: &mut Settings, answer_missing: bool, jev_missing: bool) {
    if !available() {
        return;
    }
    if jev_missing {
        settings.jev.url = URL.into();
        settings.jev.model = MODEL.into();
        settings.jev.auth_mode = ModelAuthMode::Bearer;
        settings.runtime.jev_concurrency = 1;
    }
    if answer_missing {
        #[cfg(target_os = "linux")]
        let defaults = runtime_dir().and_then(|dir| read_intranet_defaults(&dir).ok());
        #[cfg(not(target_os = "linux"))]
        let defaults: Option<(String, String)> = None;
        let (url, model) = defaults.unwrap_or_else(|| (settings.answer.url.clone(), settings.answer.model.clone()));
        #[cfg(windows)]
        let (url, model) = ("https://api.deepseek.com".into(), "deepseek-flash".into());
        settings.answer.url = url;
        settings.answer.model = model;
        settings.answer.models = vec![settings.answer.model.clone()];
    }
}

#[cfg(any(target_os = "linux", test))]
fn read_intranet_defaults(dir: &Path) -> Result<(String, String)> {
    #[derive(serde::Deserialize)]
    #[serde(deny_unknown_fields)]
    struct Defaults { schema: u32, answer_url: String, answer_model: String }
    let defaults: Defaults = serde_json::from_slice(&std::fs::read(dir.join("intranet-defaults.json"))?)?;
    let url = reqwest::Url::parse(&defaults.answer_url)?;
    anyhow::ensure!(defaults.schema == 1 && matches!(url.scheme(), "http" | "https")
        && url.host_str().is_some() && url.username().is_empty() && url.password().is_none()
        && url.query().is_none() && url.fragment().is_none()
        && !defaults.answer_model.trim().is_empty(), "离线包的内网模型预设无效");
    Ok((defaults.answer_url, defaults.answer_model))
}

pub(crate) fn available() -> bool {
    #[cfg(any(windows, target_os = "linux"))]
    { runtime_dir().is_some() }
    #[cfg(not(any(windows, target_os = "linux")))]
    { false }
}

pub(crate) async fn resolve(data: &Path, settings: &Settings, cancel: &CancellationToken) -> Result<(ModelConfig, String)> {
    if !selected(&settings.jev) {
        return Ok((settings.jev.clone(), crate::models::jev_secret(data, &settings.jev)?));
    }
    let key = if settings.answer.auth_mode == ModelAuthMode::None {
        String::new()
    } else {
        crate::models::secret(data, "answer").context("请先配置 DeepSeek API 密钥")?
    };
    let answer = settings.answer.clone();
    let data = data.to_owned();
    let cancel = cancel.clone();
    let (url, token) = tokio::task::spawn_blocking(move || start(&data, &answer, &key, &cancel)).await??;
    Ok((ModelConfig { url, auth_mode: ModelAuthMode::Bearer, ..settings.jev.clone() }, token))
}

#[cfg(not(any(windows, target_os = "linux")))]
fn start(_: &Path, _: &ModelConfig, _: &str, _: &CancellationToken) -> Result<(String, String)> {
    anyhow::bail!("当前安装包没有内置 BGE 运行时")
}

#[cfg(any(windows, target_os = "linux"))]
fn runtime_dir() -> Option<std::path::PathBuf> {
    let exe = std::env::current_exe().ok()?;
    runtime_near(&exe)
}

// The CLI lives in bin/, while the desktop executable lives at the resource root.
#[cfg(any(windows, target_os = "linux", test))]
fn runtime_near(exe: &Path) -> Option<PathBuf> {
    exe.parent()?.ancestors().take(2)
        .flat_map(|root| [root.join("local-model"), root.join("lib/SAG Wiki/local-model")])
        .find(|dir| dir.join(python_relative()).is_file())
}

#[cfg(any(windows, target_os = "linux", test))]
fn python_relative() -> &'static str {
    if cfg!(windows) { "python/python.exe" } else { "python/bin/python3.12" }
}

#[cfg(any(windows, target_os = "linux", test))]
fn validate_runtime(dir: &Path) -> Result<()> {
    for file in [python_relative(), "local_decision.py", "local_reranker.py",
                 "bge/config.json", "bge/tokenizer_config.json", "bge/tokenizer.json",
                 "bge/model.safetensors"] {
        if !dir.join(file).is_file() {
            anyhow::bail!("内置 BGE 安装不完整，缺少 {file}。请重新安装完整专网包");
        }
    }
    Ok(())
}

#[cfg(any(windows, target_os = "linux", test))]
fn read_ready(output: impl std::io::Read) -> Option<u16> {
    use std::io::{BufRead, BufReader};
    // Dependency notices must not be mistaken for the readiness message.
    // Bound all pre-ready output, including an unterminated line.
    for line in BufReader::new(output.take(64 * 1024)).lines() {
        let line = line.ok()?;
        if let Some(port) = line.trim().strip_prefix("SAG_READY ") {
            return port.parse::<u16>().ok().filter(|port| *port != 0);
        }
    }
    None
}

#[cfg(any(windows, target_os = "linux", test))]
fn wait_ready(child: &mut std::process::Child, cancel: &CancellationToken,
              timeout: std::time::Duration) -> Result<u16> {
    use std::{sync::mpsc, time::{Duration, Instant}};
    let output = child.stdout.take().context("无法读取本地模型端口")?;
    let (send, receive) = mpsc::sync_channel(1);
    std::thread::spawn(move || { let _ = send.send(read_ready(output)); });
    let deadline = Instant::now() + timeout;
    let result = loop {
        if cancel.is_cancelled() { break Err(anyhow::anyhow!("已停止内置 BGE 启动")); }
        if let Some(status) = child.try_wait()? {
            break Err(anyhow::anyhow!("内置 BGE 进程已退出（{status}）"));
        }
        if Instant::now() >= deadline {
            break Err(anyhow::anyhow!("内置 BGE 加载超时（{} 秒），请检查可用内存及启动日志", timeout.as_secs()));
        }
        match receive.recv_timeout(Duration::from_millis(100)) {
            Ok(Some(port)) => break Ok(port),
            Ok(None) | Err(mpsc::RecvTimeoutError::Disconnected) => {
                break Err(anyhow::anyhow!("内置 BGE 在就绪前关闭了输出，请检查启动日志"));
            }
            Err(mpsc::RecvTimeoutError::Timeout) => {}
        }
    };
    if result.is_err() {
        let _ = child.kill();
        let _ = child.wait();
    }
    result
}

#[cfg(any(windows, target_os = "linux"))]
fn start(data: &Path, config: &ModelConfig, key: &str, cancel: &CancellationToken) -> Result<(String, String)> {
    #[cfg(windows)]
    use std::os::windows::process::CommandExt;
    use std::process::{Child, Command, Stdio};
    use std::sync::{Mutex, TryLockError};
    use std::time::Duration;

    struct Running {
        child: Child,
        identity: [u8; 32],
        port: u16,
        token: String,
    }

    use sha2::{Digest, Sha256};
    let endpoint = crate::models::endpoint(config, false);
    let identity: [u8; 32] = Sha256::digest(
        serde_json::to_vec(&(&endpoint, &config.model, key))?
    ).into();
    static RUNNING: Mutex<Option<Running>> = Mutex::new(None);
    let mut running = loop {
        if cancel.is_cancelled() { anyhow::bail!("已停止内置 BGE 启动"); }
        match RUNNING.try_lock() {
            Ok(guard) => break guard,
            Err(TryLockError::WouldBlock) => std::thread::sleep(Duration::from_millis(100)),
            Err(_) => anyhow::bail!("本地模型状态不可用"),
        }
    };
    if let Some(active) = running.as_mut() {
        if active.identity == identity && active.child.try_wait()?.is_none() {
            return Ok((format!("http://127.0.0.1:{}/v1/systemone", active.port), active.token.clone()));
        }
    }
    if let Some(mut old) = running.take() {
        let _ = old.child.kill();
        let _ = old.child.wait();
    }

    let dir = runtime_dir().context("当前安装包没有内置 BGE 运行时")?;
    validate_runtime(&dir)?;
    let logs = data.join("local-model");
    std::fs::create_dir_all(&logs).context("无法创建本地模型日志目录")?;
    let log_path = logs.join("startup.log");
    let log = std::fs::File::create(&log_path).context("无法创建本地模型启动日志")?;
    let token = uuid::Uuid::new_v4().to_string();
    let mut command = Command::new(dir.join(python_relative()));
    command
        .args(["-I", "-u", "-X", "utf8"])
        .arg(dir.join("local_decision.py"))
        .args(["--port", "0", "--model", MODEL, "--reranker-dir"])
        .arg(dir.join("bge"))
        .args(["--planner-model", &config.model, "--deepseek-url", &endpoint,
               "--planner-expand", "--timeout", "15", "--managed-stdio"])
        .env("DEEPSEEK_API_KEY", key)
        .env("SAG_ADAPTER_TOKEN", &token)
        .env("HF_HUB_OFFLINE", "1")
        .env("TRANSFORMERS_OFFLINE", "1")
        .env("TOKENIZERS_PARALLELISM", "false")
        .env("OMP_NUM_THREADS", "1")
        .env("MKL_NUM_THREADS", "1")
        .env("PYTHONFAULTHANDLER", "1")
        .env("HF_HOME", logs.join("cache"))
        .env("PYTHONIOENCODING", "utf-8")
        .current_dir(&dir)
        .stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::from(log));
    #[cfg(windows)]
    command.creation_flags(0x08000000);
    #[cfg(target_os = "linux")]
    command.env("SAG_CPU_BASELINE", "1").env("OPENBLAS_NUM_THREADS", "1");
    let mut child = command.spawn().context("无法启动内置 BGE")?;
    let port = wait_ready(&mut child, cancel, Duration::from_secs(300))
        .map_err(|error| anyhow::anyhow!("{error}。启动日志：{}", log_path.display()))?;
    *running = Some(Running { child, identity, port, token: token.clone() });
    Ok((format!("http://127.0.0.1:{port}/v1/systemone"), token))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn readiness_ignores_notices_and_rejects_invalid_ports() {
        assert_eq!(read_ready(&b"dependency notice\r\nSAG_READY 12345\r\n"[..]), Some(12345));
        for output in ["12345\n", "SAG_READY 0\n", "SAG_READY 65536\n", ""] {
            assert_eq!(read_ready(output.as_bytes()), None);
        }
        assert_eq!(read_ready(format!("{}\nSAG_READY 12345\n", "x".repeat(65536)).as_bytes()), None);
    }

    #[test]
    fn finds_runtime_for_both_binary_locations_and_reports_missing_files() {
        let root = tempfile::tempdir().unwrap();
        let dir = root.path().join("local-model");
        let interpreter = dir.join(python_relative());
        std::fs::create_dir_all(interpreter.parent().unwrap()).unwrap();
        std::fs::write(interpreter, []).unwrap();
        assert_eq!(runtime_near(&root.path().join("bin/sag.exe")), Some(dir.clone()));
        assert_eq!(runtime_near(&root.path().join("sag-desktop.exe")), Some(dir.clone()));
        assert!(validate_runtime(&dir).unwrap_err().to_string().contains("local_decision.py"));
    }

    #[test]
    fn intranet_defaults_reject_secrets_and_invalid_endpoints() {
        let root = tempfile::tempdir().unwrap();
        let file = root.path().join("intranet-defaults.json");
        for invalid in [
            r#"{"schema":1,"answer_url":"http://user:secret@localhost/v1","answer_model":"deepseek"}"#,
            r#"{"schema":1,"answer_url":"http://localhost/v1?key=secret","answer_model":"deepseek"}"#,
            r#"{"schema":1,"answer_url":"file:///tmp/model","answer_model":"deepseek"}"#,
            r#"{"schema":1,"answer_url":"http://localhost/v1","answer_model":"deepseek","key":"secret"}"#,
            r#"{"schema":1,"answer_url":"http://localhost/v1","answer_model":" "}"#,
        ] {
            std::fs::write(&file, invalid).unwrap();
            assert!(read_intranet_defaults(root.path()).is_err());
        }
        std::fs::write(&file, r#"{"schema":1,"answer_url":"http://127.0.0.1:7000/v1","answer_model":"deepseek"}"#).unwrap();
        assert_eq!(read_intranet_defaults(root.path()).unwrap(),
            ("http://127.0.0.1:7000/v1".into(), "deepseek".into()));
    }

    #[test]
    fn finds_private_linux_desktop_resource_layout() {
        let root = tempfile::tempdir().unwrap();
        let dir = root.path().join("usr/lib/SAG Wiki/local-model");
        let python = dir.join(python_relative());
        std::fs::create_dir_all(python.parent().unwrap()).unwrap();
        std::fs::write(python, []).unwrap();
        assert_eq!(runtime_near(&root.path().join("usr/bin/sag-desktop")), Some(dir));
    }

    #[cfg(unix)]
    #[test]
    fn startup_cancellation_kills_and_reaps_the_worker() {
        use std::process::{Command, Stdio};
        let mut child = Command::new("sh").args(["-c", "read answer"])
            .stdin(Stdio::piped()).stdout(Stdio::piped()).spawn().unwrap();
        let cancel = CancellationToken::new();
        cancel.cancel();
        assert!(wait_ready(&mut child, &cancel, std::time::Duration::from_secs(5))
            .unwrap_err().to_string().contains("已停止"));
        assert!(child.try_wait().unwrap().is_some());
    }

    #[cfg(unix)]
    #[test]
    fn startup_timeout_kills_and_reaps_the_worker() {
        use std::process::{Command, Stdio};
        let mut child = Command::new("sh").args(["-c", "read answer"])
            .stdin(Stdio::piped()).stdout(Stdio::piped()).spawn().unwrap();
        assert!(wait_ready(&mut child, &CancellationToken::new(), std::time::Duration::from_millis(100))
            .unwrap_err().to_string().contains("加载超时"));
        assert!(child.try_wait().unwrap().is_some());
    }
}
