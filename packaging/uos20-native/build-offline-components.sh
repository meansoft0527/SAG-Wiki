#!/bin/bash
# Online build host only. Target installation never invokes uv or a downloader.
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1
[[ $(uname -s) = Linux && $(uname -m) = x86_64 ]]
root=$(cd "$(dirname "$0")/../.." && pwd)
output=$(realpath -m "${1:?output directory required}")
defaults=$(realpath "${2:?package-local intranet defaults JSON required}")
uv=${SAG_UV:?path to verified uv 0.12.1 required}
[[ ! -e "$output" ]] || { echo 'Refusing to replace an existing offline build' >&2; exit 2; }
mkdir -p "$output/.build" "$output/qa"
export UV_PYTHON_INSTALL_DIR="$output/.build/managed"
"$uv" python install cpython-3.12.13-linux-x86_64-gnu
interpreter=$(find "$UV_PYTHON_INSTALL_DIR" -path '*/bin/python3.12' -type f | head -1)
test -n "$interpreter"
python_home=$(dirname "$(dirname "$interpreter")")
for profile in documents media; do
  stage="$output/.build/$profile"
  mkdir -p "$stage"
  cp -a "$python_home" "$stage/python"
  options=(--no-build)
  if [[ "$profile" = media ]]; then
    options=(--only-binary :all: --no-binary openai-whisper --build-constraints "$root/scripts/docling/build-constraints-media.txt")
  fi
  "$uv" pip install --python "$stage/python/bin/python3.12" --target "$stage/site-packages" \
    --require-hashes --torch-backend cpu "${options[@]}" \
    --requirements "$root/packaging/uos20-native/requirements-$profile-phenom.txt"
  if [[ "$profile" = documents ]]; then
    PYTHONPATH="$stage/site-packages" "$stage/python/bin/python3.12" -m docling.cli.tools models download \
      layout tableformer rapidocr --rapidocr-backend-lang onnxruntime:ch --output-dir "$stage/models"
    extra=()
  else
    PYTHONPATH="$stage/site-packages" "$stage/python/bin/python3.12" "$root/core/src/docling_media_setup.py" \
      --download-media-models native "$stage"
    extra=(--media-bin "$stage/bin")
  fi
  python3 "$root/scripts/package-docling-component.py" --platform linux-x86_64 --profile "$profile" \
    --python-runtime "$stage/python" --site-packages "$stage/site-packages" --models "$stage/models" \
    --requirements-lock "$root/packaging/uos20-native/requirements-$profile-phenom.txt" \
    --autoinstall "${extra[@]}" --output "$output/components/docling-$profile"
done

# The reranker uses the same independent CPU Python/dependency set as documents.
local_model="$output/local-model"
mkdir -p "$local_model"
cp -a "$output/.build/documents/python" "$local_model/python"
cp -a "$output/.build/documents/site-packages/." "$local_model/python/lib/python3.12/site-packages/"
cp "$root/scripts/local_decision.py" "$root/scripts/local_reranker.py" "$local_model/"
cp "$defaults" "$local_model/intranet-defaults.json"
"$local_model/python/bin/python3.12" - "$local_model" <<'PY'
import json,sys
from pathlib import Path
from urllib.parse import urlsplit
from huggingface_hub import HfApi, snapshot_download
root=Path(sys.argv[1])
defaults=json.loads((root/'intranet-defaults.json').read_text())
assert set(defaults)=={'schema','answer_url','answer_model'} and defaults['schema']==1
url=urlsplit(defaults['answer_url'])
assert url.scheme in ('http','https') and url.hostname and not url.username and not url.password
assert not url.query and not url.fragment and defaults['answer_model'].strip()
repository='BAAI/bge-reranker-v2-m3'
revision=HfApi().model_info(repository).sha
snapshot_download(repository,revision=revision,local_dir=root/'bge',
    allow_patterns=['config.json','model.safetensors','tokenizer.json','tokenizer_config.json',
                    'sentencepiece.bpe.model','special_tokens_map.json','README.md','LICENSE*'])
(root/'model-source.json').write_text(json.dumps({'repository':repository,'revision':revision},indent=2)+'\n')
PY
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_DATASETS_OFFLINE=1
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 SAG_CPU_BASELINE=1
"$local_model/python/bin/python3.12" -I "$local_model/local_decision.py" \
  --reranker-dir "$local_model/bge" --check-runtime > "$output/qa/bge-runtime.log" 2>&1
for source in scanned-probe.pdf image-probe.png; do
  component="$output/components/docling-documents"
  PYTHONPATH="$component/site-packages" "$component/python/bin/python3.12" "$root/core/src/docling_runner.py" \
    "$root/core/assets/$source" --artifacts-path "$component/models" --output-file "$output/qa/$source.md" --probe \
    > "$output/qa/$source.log" 2>&1
done
component="$output/components/docling-media"
PATH="$component/bin:$PATH" PYTHONPATH="$component/site-packages" \
  "$component/python/bin/python3.12" "$root/core/src/docling_media_runner.py" \
  "$root/core/assets/media-probe.wav" --artifacts-path "$component/models" \
  --output-file "$output/qa/media.md" --probe > "$output/qa/media.log" 2>&1
for profile in documents media; do
  python3 "$root/scripts/package-docling-component.py" --verify "$output/components/docling-$profile"
done
echo 'Real-model component probes passed on build host; Phenom VM acceptance is still required.'
