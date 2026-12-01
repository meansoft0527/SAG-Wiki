#!/usr/bin/env python3
"""Combine the small-enough NSIS installer and verified companion OCR payload."""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
from zipfile import ZipFile, ZIP_DEFLATED, ZIP_STORED


def digest(path):
    value = hashlib.sha256()
    with path.open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


README = '''SAG Wiki 0.3.11 Windows x64 专网检索与文件扫描修复版 v4

本次修复：内置问答检索被 120 秒 MCP 外层时限中断；macOS ._ 元数据文件被误作正文解析。
内置检索总时限至少 900 秒（15 分钟），模型单次请求时限独立；可点击停止。
本地 BGE 每个 HTTP 批次最多 8 个候选，串行评分；保留全部候选与编号。
跳过 ._ 附属元数据及 ~$ Office 锁文件。完整重新扫描清除它们旧的当前失败状态。
正常命名的损坏文件仍报告错误，不能据此认定所有失败都来自附属文件。
沿用 CPU 兼容 v3 策略与 NumPy 2.3.5；随包 BGE CPU 诊断工具仍为 v3。
Docling 文档运行器和纯图片 PDF 验收沿用 v3；完整 OCR 组件仍为 documents.2。
保留资料、索引和模型连接配置，无需先卸载原软件。

安装步骤
1. 在目标 Windows 电脑上完整解压本套装。不要在压缩包中直接打开 EXE。
   安装 EXE 必须与 components 文件夹处于同一个目录，不要只复制 EXE。
2. 关闭 SAG Wiki 和 BGE 诊断工具，双击安装 EXE，安装到原来的 SAG Wiki 目录。
   安装程序从套装离线复制 OCR 组件，不需要访问公网。
3. 安装后可双击安装目录内 local-model/sag-bge-diagnostics.exe 自检。
   确认窗口显示 v3，日志中出现 CPU compatibility v3 和 RESULT: OK。
   随包诊断自动识别运行环境，不使用 PowerShell。日志位置在窗口中显示。
4. 在 SAG Wiki 的 设置 → 文件设置 → 配置 Docling 点击“安装”。
   应用将校验并试跑已随包复制的 OCR 组件，成功后启用。
   若自动复制未成功，点击“导入离线组件”，选择本套装中的
   components/docling-documents 目录。
5. 如果以前已安装的组件仍不可用，可先在配置 Docling 中卸载组件，
   再点击“安装”，启用随包的 2.140.0-documents.2 修订版。原资料与已有索引保留。
6. 对此前失败的文件夹重新索引，再验证搜索与问答。

验收边界
本套装已完成代码回归、Windows 交叉编译、依赖与组件完整性检查、安装包检查。
实际 BGE 推理、断网 OCR、DeepSeek 内网接口仍须在目标 Windows 电脑上验收。
本次修正已确认的 MCP 外层总时限冲突；截图中的 ._ 文件按附属元数据过滤。
其余失败文件的完整清单尚未取得，不能保证全部由同一原因导致。
成功标准：BGE 日志 RESULT: OK；Docling 安装可用；失败文件重新索引后可搜索；
问答实际引用资料且无 BGE 工具错误。构建电脑是 macOS，不能代替目标 Windows 验收。
本套装不包含业务资料和 API 密钥；问答仍使用应用内已配置的模型服务。
'''


def package(installer, component, output):
    if output.exists():
        raise ValueError('Refusing to overwrite an existing offline kit')
    if installer.stat().st_size >= 2 * 1024**3 or installer.open('rb').read(2) != b'MZ':
        raise ValueError('Expected a Windows NSIS installer below its executable size limit')
    manifest_path = component / 'manifest.json'
    manifest = json.loads(manifest_path.read_text())
    if manifest['platform'] != 'windows-x86_64' or manifest['component_version'] != '2.140.0-documents.2':
        raise ValueError('Expected the corrected Windows document component')
    files = []
    for entry in manifest['files']:
        relative = PurePosixPath(entry['path'])
        if relative.is_absolute() or '..' in relative.parts or '\\' in entry['path'] or ':' in entry['path']:
            raise ValueError('Invalid component manifest path')
        path = component / entry['path']
        if path.is_symlink() or not path.is_file() or path.stat().st_size != entry['size'] or digest(path) != entry['sha256']:
            raise ValueError(f'Component verification failed: {entry["path"]}')
        files.append((path, entry['path']))
    checksums = f'{digest(installer)}  {installer.name}\n{digest(manifest_path)}  components/docling-documents/manifest.json\n'
    output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(output, 'w', allowZip64=True, compression=ZIP_DEFLATED, compresslevel=6) as archive:
        archive.write(installer, installer.name, compress_type=ZIP_STORED)
        archive.writestr('使用说明.txt', b'\xef\xbb\xbf' + README.encode('utf-8'))
        archive.writestr('SHA256SUMS.txt', checksums)
        archive.write(manifest_path, 'components/docling-documents/manifest.json')
        for path, relative in files:
            archive.write(path, 'components/docling-documents/' + relative)
    with ZipFile(output) as archive:
        bad = archive.testzip()
        if bad:
            raise ValueError(f'Archive CRC failure: {bad}')
    checksum = digest(output)
    output.with_suffix(output.suffix + '.sha256').write_text(f'{checksum}  {output.name}\n', encoding='utf-8')
    return output


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--installer', type=Path, required=True)
    parser.add_argument('--component', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    print(package(args.installer, args.component, args.output).resolve())
