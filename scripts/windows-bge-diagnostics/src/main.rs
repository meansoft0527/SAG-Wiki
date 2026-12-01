//! Standalone offline diagnostics; uses no shell, PowerShell, or system Python.
use std::{
    fs::{self, File},
    io::{self, Write},
    path::{Path, PathBuf},
    process::{Command, Stdio},
    time::{Duration, Instant, SystemTime},
};

type CheckResult<T> = Result<T, String>;

fn cpu_description() -> String {
    let description = format!("CPU: {}; logical processors: {}",
        std::env::var("PROCESSOR_IDENTIFIER").unwrap_or_else(|_| std::env::consts::ARCH.into()),
        std::thread::available_parallelism().map(|n| n.to_string()).unwrap_or_else(|_| "unknown".into()));
    #[cfg(target_arch = "x86_64")]
    let description = format!("{description}; SSE4.2={}; AVX={}; AVX2={}; FMA={}",
        std::is_x86_feature_detected!("sse4.2"), std::is_x86_feature_detected!("avx"),
        std::is_x86_feature_detected!("avx2"), std::is_x86_feature_detected!("fma"));
    description
}

fn exit_failure(status: std::process::ExitStatus) -> String {
    let code = status.code().map(|code| code as u32);
    let detail = match code {
        Some(0xc0000094) => "原生推理发生整数除零异常；请核对日志中的 CPU compatibility v3、算子阶段和 CPU 特征。",
        Some(0xc000001d) => "原生库执行了当前 CPU 不支持的指令；请核对 CPU 特征与运行依赖。",
        _ => "详细错误已写入日志。",
    };
    format!("BGE 自检失败，进程退出状态：{status}。{detail}")
}

fn create_log(directory: &Path) -> io::Result<(PathBuf, File)> {
    let path = directory.join("bge-self-check.log");
    match File::create(&path) {
        Ok(file) => Ok((path, file)),
        Err(_) => {
            let path = std::env::temp_dir().join(format!("sag-bge-self-check-{}.log", std::process::id()));
            File::create(&path).map(|file| (path, file))
        }
    }
}

fn record(log: &mut File, message: &str) -> CheckResult<()> {
    writeln!(log, "{message}").and_then(|_| log.flush())
        .map_err(|error| format!("无法写入诊断日志：{error}"))
}

fn input_path(text: &str) -> PathBuf {
    PathBuf::from(text.trim().trim_matches('"'))
}

fn locate_runtime(input: &Path) -> CheckResult<PathBuf> {
    let root = if input.is_file() {
        input.parent().ok_or("无法确定程序所在目录")?
    } else {
        input
    };
    if !root.is_dir() {
        return Err(format!("安装目录不存在：{}。请输入 SAG Wiki 的安装目录或程序完整路径。", input.display()));
    }
    // Accept the installation root, local-model itself, or bin/sag.exe.
    let candidates = [root.join("local-model"), root.to_path_buf(),
        root.parent().unwrap_or(root).join("local-model")];
    for dir in candidates {
        if dir.join("python/python.exe").is_file() {
            return fs::canonicalize(dir).map_err(|error| format!("无法读取 BGE 目录：{error}"));
        }
    }
    Err(format!("所选位置未找到 local-model\\python\\python.exe：{}。请确认选择了带 BGE 的完整 SAG Wiki 安装目录。", input.display()))
}

fn check_runtime(input: &Path, bundle: &Path, log: &mut File, timeout: Duration) -> CheckResult<()> {
    record(log, &format!("Selected location: {}", input.display()))?;
    let runtime = locate_runtime(input)?;
    record(log, &format!("BGE runtime: {}", runtime.display()))?;
    for file in ["python/python.exe", "bge/config.json", "bge/tokenizer_config.json",
        "bge/tokenizer.json", "bge/model.safetensors"] {
        if !runtime.join(file).is_file() {
            return Err(format!("缺少 BGE 运行文件：{file}"));
        }
        record(log, &format!("File OK: {file}"))?;
    }
    // Always use the adapter shipped with this diagnostic, including on old installs.
    for file in ["local_decision.py", "local_reranker.py"] {
        if !bundle.join(file).is_file() {
            return Err(format!("诊断包缺少 {file}。请完整解压 ZIP 后运行，不要只复制 exe。"));
        }
    }
    record(log, "Starting offline dependency, model loading and synthetic Chinese inference check.")?;
    println!("正在检查依赖、加载 BGE 并运行中文合成文本自检，请等待。\n详细进度会持续写入日志；最长等待 5 分钟。");
    let stdout = log.try_clone().map_err(|error| format!("无法准备诊断输出：{error}"))?;
    let stderr = log.try_clone().map_err(|error| format!("无法准备诊断错误输出：{error}"))?;
    let mut child = Command::new(runtime.join("python/python.exe"))
        .args(["-I", "-u", "-X", "utf8"])
        .arg(bundle.join("local_decision.py"))
        .arg("--check-runtime").arg("--reranker-dir").arg(runtime.join("bge"))
        .env("PYTHONIOENCODING", "utf-8")
        .env("HF_HUB_OFFLINE", "1").env("TRANSFORMERS_OFFLINE", "1")
        .env("TOKENIZERS_PARALLELISM", "false")
        .env("OMP_NUM_THREADS", "1").env("MKL_NUM_THREADS", "1")
        .env("PYTHONFAULTHANDLER", "1")
        .current_dir(&runtime)
        .stdin(Stdio::null()).stdout(Stdio::from(stdout)).stderr(Stdio::from(stderr))
        .spawn().map_err(|error| format!("无法启动安装包内的 Python：{error}"))?;
    let start = Instant::now();
    let outcome = loop {
        match child.try_wait() {
            Ok(Some(status)) if status.success() => break Ok(()),
            Ok(Some(status)) => break Err(exit_failure(status)),
            Err(error) => break Err(format!("无法读取 BGE 自检进程状态：{error}")),
            Ok(None) => {}
        }
        if start.elapsed() >= timeout {
            break Err("BGE 自检加载超时。请查看日志最后停在哪个阶段。".into());
        }
        std::thread::sleep(Duration::from_millis(100));
    };
    if outcome.is_err() {
        let _ = child.kill();
        let _ = child.wait();
    }
    record(log, &format!("Elapsed: {:.1} seconds", start.elapsed().as_secs_f64()))?;
    outcome
}

fn diagnose(input: &Path, bundle: &Path, log: &mut File, timeout: Duration) -> CheckResult<()> {
    let result = check_runtime(input, bundle, log, timeout);
    match &result {
        Ok(()) => record(log, "RESULT: OK - offline BGE inference passed.")?,
        Err(error) => record(log, &format!("RESULT: FAILED - {error}"))?,
    }
    result
}

#[cfg(windows)]
fn configure_console() {
    #[link(name = "kernel32")]
    extern "system" {
        fn SetConsoleOutputCP(codepage: u32) -> i32;
        fn SetConsoleCP(codepage: u32) -> i32;
    }
    unsafe { SetConsoleOutputCP(65001); SetConsoleCP(65001); }
}
#[cfg(not(windows))]
fn configure_console() {}

fn run() -> CheckResult<()> {
    let exe = std::env::current_exe().map_err(|error| error.to_string())?;
    let bundle = exe.parent().ok_or("无法确定诊断工具目录")?;
    // Create and flush the log before prompting for or validating any path.
    let (path, mut log) = create_log(bundle).map_err(|error| format!("无法创建日志：{error}"))?;
    record(&mut log, &format!("SAG Wiki BGE offline diagnostics v3 (CPU compatibility)\nStarted: {:?}\nOS: {} {}\nNo PowerShell; no API requests; no business documents.",
        SystemTime::now(), std::env::consts::OS, std::env::consts::ARCH))?;
    record(&mut log, &cpu_description())?;
    println!("日志已创建：{}\n", path.display());
    let input = match std::env::args_os().nth(1) {
        Some(value) => PathBuf::from(value),
        None if bundle.join("python/python.exe").is_file() => bundle.to_path_buf(),
        None => {
            println!("请输入 SAG Wiki 安装目录，或直接粘贴 SAG Wiki 程序的完整路径：");
            let mut text = String::new();
            io::stdin().read_line(&mut text).map_err(|error| error.to_string())?;
            input_path(&text)
        }
    };
    let result = diagnose(&input, bundle, &mut log, Duration::from_secs(300));
    match &result {
        Ok(()) => println!("\nBGE 离线自检通过。"),
        Err(error) => println!("\n{error}"),
    }
    println!("\n请将此日志发回：{}", path.display());
    result
}

fn main() {
    configure_console();
    println!("SAG Wiki · Windows BGE 离线诊断 v3（CPU 兼容版）\n");
    let result = run();
    if let Err(error) = &result { eprintln!("\n诊断未通过：{error}"); }
    println!("\n按回车键关闭窗口。");
    let _ = io::stdin().read_line(&mut String::new());
    if result.is_err() { std::process::exit(1); }
}

#[cfg(test)]
mod tests {
    use super::*;
    struct Temp(PathBuf);
    impl Temp {
        fn new() -> Self {
            use std::sync::atomic::{AtomicUsize, Ordering};
            static NEXT: AtomicUsize = AtomicUsize::new(0);
            let stamp = SystemTime::now().duration_since(SystemTime::UNIX_EPOCH).unwrap().as_nanos();
            let root = std::env::temp_dir().join(format!("sag-bge-diag-{}-{stamp}-{}", std::process::id(), NEXT.fetch_add(1, Ordering::Relaxed)));
            fs::create_dir_all(&root).unwrap(); Self(root)
        }
        fn put(&self, file: &str, bytes: &[u8]) {
            let path = self.0.join(file); fs::create_dir_all(path.parent().unwrap()).unwrap();
            fs::write(path, bytes).unwrap();
        }
    }
    impl Drop for Temp { fn drop(&mut self) { let _ = fs::remove_dir_all(&self.0); } }

    #[test]
    fn accepts_root_runtime_and_executable_paths_with_spaces_and_chinese() {
        let root = Temp::new();
        root.put("安装目录 SAG Wiki/local-model/python/python.exe", b"");
        root.put("安装目录 SAG Wiki/sag-desktop.exe", b"");
        root.put("安装目录 SAG Wiki/bin/sag.exe", b"");
        let install = root.0.join("安装目录 SAG Wiki");
        let expected = install.join("local-model").canonicalize().unwrap();
        for path in [&install, &install.join("local-model"), &install.join("sag-desktop.exe"), &install.join("bin/sag.exe")] {
            assert_eq!(locate_runtime(path).unwrap(), expected);
        }
        assert_eq!(input_path("  \"C:\\Program Files\\SAG Wiki\" \r\n"), PathBuf::from("C:\\Program Files\\SAG Wiki"));
    }

    #[test]
    fn invalid_install_directory_still_leaves_a_complete_failure_log() {
        let root = Temp::new();
        let (path, mut log) = create_log(&root.0).unwrap();
        assert!(diagnose(&root.0.join("missing"), &root.0, &mut log, Duration::from_secs(1)).is_err());
        let text = fs::read_to_string(path).unwrap();
        assert!(text.contains("RESULT: FAILED") && text.contains("安装目录不存在"));
    }

    #[test]
    fn unavailable_output_directory_falls_back_to_temp_log() {
        let root = Temp::new();
        let (path, mut log) = create_log(&root.0.join("missing")).unwrap();
        record(&mut log, "fallback works").unwrap();
        assert_eq!(fs::read_to_string(&path).unwrap().trim(), "fallback works");
        drop(log); fs::remove_file(path).unwrap();
    }

    #[cfg(unix)]
    #[test]
    fn captures_python_failure_and_stdout_without_a_shell_launcher() {
        use std::os::unix::fs::PermissionsExt;
        let root = Temp::new();
        root.put("local-model/python/python.exe", b"#!/bin/sh\necho stdout-marker\necho 'missing native DLL' >&2\nexit 23\n");
        fs::set_permissions(root.0.join("local-model/python/python.exe"), fs::Permissions::from_mode(0o755)).unwrap();
        for file in ["local_decision.py", "local_reranker.py", "local-model/bge/config.json",
            "local-model/bge/tokenizer_config.json", "local-model/bge/tokenizer.json", "local-model/bge/model.safetensors"] { root.put(file, b""); }
        let (path, mut log) = create_log(&root.0).unwrap();
        assert!(diagnose(&root.0, &root.0, &mut log, Duration::from_secs(2)).is_err());
        let text = fs::read_to_string(path).unwrap();
        for marker in ["stdout-marker", "missing native DLL", "23", "RESULT: FAILED"] { assert!(text.contains(marker)); }
    }

    #[cfg(unix)]
    #[test]
    fn records_success_and_terminates_timed_out_worker() {
        use std::os::unix::fs::PermissionsExt;
        for (program, passes) in [("#!/bin/sh\necho inference-passed\n", true), ("#!/bin/sh\nexec sleep 10\n", false)] {
            let root = Temp::new();
            root.put("local-model/python/python.exe", program.as_bytes());
            fs::set_permissions(root.0.join("local-model/python/python.exe"), fs::Permissions::from_mode(0o755)).unwrap();
            for file in ["local_decision.py", "local_reranker.py", "local-model/bge/config.json",
                "local-model/bge/tokenizer_config.json", "local-model/bge/tokenizer.json", "local-model/bge/model.safetensors"] { root.put(file, b""); }
            let (path, mut log) = create_log(&root.0).unwrap();
            let start = Instant::now();
            let timeout = if passes { Duration::from_secs(3) } else { Duration::from_millis(200) };
            let result = diagnose(&root.0, &root.0, &mut log, timeout);
            assert_eq!(result.is_ok(), passes, "{result:?}");
            assert!(start.elapsed() < Duration::from_secs(5));
            let text = fs::read_to_string(path).unwrap();
            assert!(text.contains(if passes { "RESULT: OK" } else { "RESULT: FAILED" }));
            if !passes { assert!(text.contains("加载超时")); }
        }
    }
}
