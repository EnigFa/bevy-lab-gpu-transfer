#!/usr/bin/env bash
set -euo pipefail

# Bootstrap ComfyUI on a fresh gpu.ai comfyui template for bevy-lab.
# Run inside the instance web console:
#   curl -sL https://raw.githubusercontent.com/EnigFa/bevy-lab-gpu-transfer/master/scripts/gpu/bootstrap_remote.sh | bash
#
# What this script does (based on 2026-12-28 run):
# - installs SDXL + VAE + Hunyuan3D wrapper + essentials into /opt/ComfyUI
# - downloads transfer scripts/manifest from public transfer repo
# - restarts ComfyUI and verifies nodes/models
#
# Known blocker (MESH): Kijai Hunyuan3D safetensors naming may mismatch current
# wrapper shapegen loader (q_proj vs query/key/value). Do a 1-part MESH smoke
# test before full batch. See docs/GPU_RUN_HANDOFF.md.

COMFY_ROOT="${COMFY_ROOT:-/opt/ComfyUI}"
WORKSPACE="${WORKSPACE:-/workspace/basis}"
TRANSFER_RAW="https://raw.githubusercontent.com/EnigFa/bevy-lab-gpu-transfer/master"

echo "== ComfyUI root: $COMFY_ROOT =="
test -f "$COMFY_ROOT/main.py" || { echo "ERROR: $COMFY_ROOT/main.py not found"; exit 1; }

mkdir -p "$COMFY_ROOT/models/checkpoints" "$COMFY_ROOT/models/vae" "$COMFY_ROOT/models/diffusion_models" "$COMFY_ROOT/custom_nodes"
mkdir -p "$WORKSPACE/configs" "$WORKSPACE/scripts/gpu"

echo "== Download SDXL checkpoint (if missing) =="
if [ ! -s "$COMFY_ROOT/models/checkpoints/sd_xl_base_1.0.safetensors" ]; then
  curl -L --fail --http1.1 -C - --retry 10 --retry-all-errors \
    -o "$COMFY_ROOT/models/checkpoints/sd_xl_base_1.0.safetensors" \
    https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0/resolve/main/sd_xl_base_1.0.safetensors
fi
ls -lh "$COMFY_ROOT/models/checkpoints/sd_xl_base_1.0.safetensors"

echo "== Download SDXL VAE (if missing) =="
if [ ! -s "$COMFY_ROOT/models/vae/sdxl_vae.safetensors" ]; then
  curl -L --fail --http1.1 -C - --retry 10 --retry-all-errors \
    -o "$COMFY_ROOT/models/vae/sdxl_vae.safetensors" \
    https://huggingface.co/madebyollin/sdxl-vae-fp16-fix/resolve/main/sdxl_vae.safetensors
fi
ls -lh "$COMFY_ROOT/models/vae/sdxl_vae.safetensors"

echo "== Install ComfyUI-Hunyuan3DWrapper (if missing) =="
if [ ! -d "$COMFY_ROOT/custom_nodes/ComfyUI-Hunyuan3DWrapper/.git" ]; then
  git clone --depth 1 https://github.com/kijai/ComfyUI-Hunyuan3DWrapper.git "$COMFY_ROOT/custom_nodes/ComfyUI-Hunyuan3DWrapper"
fi
python3 -m pip install -r "$COMFY_ROOT/custom_nodes/ComfyUI-Hunyuan3DWrapper/requirements.txt" || echo "WARN: pip requirements for Hunyuan3DWrapper had errors (check output)"

echo "== Install ComfyUI_essentials (needed by some workflows) =="
if [ ! -d "$COMFY_ROOT/custom_nodes/ComfyUI_essentials/.git" ]; then
  git clone --depth 1 https://github.com/cubiq/ComfyUI_essentials.git "$COMFY_ROOT/custom_nodes/ComfyUI_essentials"
fi
python3 -m pip install -r "$COMFY_ROOT/custom_nodes/ComfyUI_essentials/requirements.txt" || echo "WARN: pip requirements for essentials had errors (known pip packaging bug possible)"

echo "== Download Hunyuan3D model (Kijai fp16) =="
# NOTE: this model may be incompatible with current wrapper shapegen key names.
# Do a 1-part smoke test before full MESH batch.
if [ ! -s "$COMFY_ROOT/models/diffusion_models/hunyuan3d-dit-v2-0-fp16.safetensors" ]; then
  curl -L --fail --http1.1 -C - --retry 10 --retry-all-errors --speed-limit 100000 --speed-time 30 \
    -o "$COMFY_ROOT/models/diffusion_models/hunyuan3d-dit-v2-0-fp16.safetensors" \
    https://huggingface.co/Kijai/Hunyuan3D-2_safetensors/resolve/main/hunyuan3d-dit-v2-0-fp16.safetensors
fi
ls -lh "$COMFY_ROOT/models/diffusion_models/hunyuan3d-dit-v2-0-fp16.safetensors"

echo "== Pull transfer files =="
curl -L --fail --http1.1 -o "$WORKSPACE/configs/gpu_batch.json" "$TRANSFER_RAW/configs/gpu_batch.json"
curl -L --fail --http1.1 -o "$WORKSPACE/scripts/gpu/run_textures.py" "$TRANSFER_RAW/scripts/gpu/run_textures.py"
curl -L --fail --http1.1 -o "$WORKSPACE/scripts/gpu/run_meshes.py" "$TRANSFER_RAW/scripts/gpu/run_meshes.py"

echo "== Restart ComfyUI =="
PID=$(pgrep -f "python3 main.py" | head -1 || true)
if [ -n "${PID}" ]; then
  kill "$PID" || true
  sleep 5
fi
if ! curl -s -o /dev/null http://127.0.0.1:8188/system_stats; then
  (cd "$COMFY_ROOT" && nohup /opt/conda/bin/python3 main.py --listen 0.0.0.0 --port 8188 > /tmp/comfyui.log 2>&1 &)
  sleep 25
fi

echo "== Verify =="
curl -s -o /dev/null -w "HTTP=%{http_code}\n" http://127.0.0.1:8188/system_stats
python3 - <<'PY'
import json, urllib.request
obj = json.loads(urllib.request.urlopen('http://127.0.0.1:8188/object_info', timeout=30).read())
for n in ["Hy3DGenerateMesh","Hy3DExportMesh","Hy3DModelLoader","ImageResize+","TransparentBGSession+"]:
    print(n, '=>', 'YES' if n in obj else 'NO')
for loader,key in [("CheckpointLoaderSimple","sd_xl_base_1.0.safetensors"),("VAELoader","sdxl_vae.safetensors")]:
    try:
        info = json.loads(urllib.request.urlopen(f'http://127.0.0.1:8188/object_info/{loader}', timeout=30).read())
        text = json.dumps(info)
        print(key, '=>', 'YES' if key in text else 'NO')
    except Exception as e:
        print(loader, '=>', 'ERR', e)
PY

echo "== Bootstrap done =="
echo "Next: run MESH smoke test before full batch:"
echo "  cd $WORKSPACE && python3 scripts/gpu/run_meshes.py --manifest configs/gpu_batch.json --refs . --out . --url http://127.0.0.1:8188 --only body_athletic"
