#!/usr/bin/env python3
"""Package the standalone Windows console diagnostic with its offline adapters."""
import argparse
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED


README = """SAG Wiki Windows BGE 离线诊断 v3（CPU 兼容版）

此版本直接运行 exe，不使用 PowerShell，不修改系统执行策略。

1. 将本 ZIP 中的所有文件完整解压到本机一个可写目录。
2. 双击 sag-bge-diagnostics.exe。
3. 工具先显示日志位置，再提示输入 SAG Wiki 安装目录。
   可以粘贴安装目录、SAG Wiki 程序的完整路径，或 local-model 目录。
   路径中可以有中文、空格、外层双引号。不要填写资料库文件夹。
   右键 SAG Wiki 桌面快捷方式，选择“打开文件所在的位置”，可以确认安装目录。
4. 等待依赖、CPU 算子、模型加载及单条/批量/重复中文合成文本自检，最长等待 5 分钟。
5. 成功或失败后窗口都会停留，按回车才关闭。
6. 将 bge-self-check.log 发回开发人员。
   日志默认位于诊断工具旁；若该目录不可写，将写入系统临时目录，
   具体位置显示在窗口的开头和结尾。

即使安装目录填错、文件缺失或 Python 启动失败，也会记录错误。
若 exe 本身被单位应用管控拦截，请联系管理员按现有管理要求运行。

不需要管理员权限，不需要系统 Python，也不需要联网或 API 密钥。
工具仅检查安装包内的 BGE 并处理合成文字，不读取业务文档、不修改索引、
不调用 DeepSeek。此版本使用关闭 MKLDNN、eager 注意力和单线程的 CPU 兼容路径。
单独运行诊断不会修改应用正在使用的适配器；正式修复须安装 CPU 兼容版安装包。
本工具不安装 OCR；日志包含 CPU 特征和实际失败阶段。
"""


def package(executable, output):
    root = Path(__file__).resolve().parents[1]
    if not executable.is_file() or executable.read_bytes()[:2] != b"MZ":
        raise ValueError("A compiled Windows diagnostic executable is required")
    output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        archive.write(executable, "sag-bge-diagnostics.exe")
        for name in ("local_decision.py", "local_reranker.py"):
            archive.write(root / "scripts" / name, name)
        archive.writestr("使用说明.txt", b"\xef\xbb\xbf" + README.encode("utf-8"))
    with ZipFile(output) as archive:
        if archive.testzip() is not None:
            raise ValueError("Diagnostic archive verification failed")
        if set(archive.namelist()) != {"sag-bge-diagnostics.exe", "local_decision.py", "local_reranker.py", "使用说明.txt"}:
            raise ValueError("Unexpected diagnostic archive contents")
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(package(args.exe, args.output).resolve())
