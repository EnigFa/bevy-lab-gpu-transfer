#!/usr/bin/env python3
"""Minimal image->3D (Batch MESH) via Hunyuan3D ComfyUI nodes.

Будує простий граф без залежностей від ComfyUI_essentials/rembg:
LoadImage -> Hy3DModelLoader -> Hy3DGenerateMesh -> Hy3DVAEDecode
-> Hy3DPostprocessMesh -> Hy3DExportMesh

Запуск (на gpu.ai):
  python scripts/gpu/run_meshes.py --manifest configs/gpu_batch.json \
      --refs . --out . --url http://127.0.0.1:8188
"""

import argparse
import base64
import copy
import json
import os
import time
import urllib.parse
import urllib.request
from pathlib import Path


class Comfy:
    def __init__(self, url: str, user: str | None = None, password: str | None = None):
        self.url = url.rstrip("/")
        self.headers = {"Content-Type": "application/json"}
        if user is not None:
            token = base64.b64encode(f"{user}:{password}".encode()).decode()
            self.headers["Authorization"] = f"Basic {token}"

    def get_bytes(self, path: str):
        req = urllib.request.Request(self.url + path, headers=self.headers)
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.read()

    def post_json(self, path: str, payload: dict):
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(self.url + path, data=data, headers=self.headers, method="POST")
        with urllib.request.urlopen(req, timeout=300) as r:
            return json.loads(r.read().decode("utf-8"))

    def upload_image(self, path: Path) -> str:
        boundary = "----bevylabBoundary7MA4YWxkTrZu0gW"
        data = path.read_bytes()
        body = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="image"; filename="{path.name}"\r\n'
            "Content-Type: image/png\r\n\r\n"
        ).encode("utf-8") + data + f"\r\n--{boundary}--\r\n".encode("utf-8")
        headers = self.headers.copy()
        headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
        req = urllib.request.Request(self.url + "/upload/image", data=body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read().decode("utf-8"))["name"]

    def wait_result(self, prompt_id: str, timeout: int = 1200):
        t0 = time.time()
        while time.time() - t0 < timeout:
            hist = json.loads(self.get_bytes(f"/history/{prompt_id}").decode("utf-8"))
            if prompt_id in hist:
                return hist[prompt_id]
            time.sleep(5)
        raise TimeoutError(f"prompt {prompt_id} не завершився за {timeout} с")


def build_graph(image_name: str, model_name: str, filename_prefix: str) -> dict:
    # Minimal graph based on installed Hunyuan3DWrapper node schemas.
    return {
        "1": {"class_type": "LoadImage", "inputs": {"image": image_name}},
        "2": {"class_type": "Hy3DModelLoader", "inputs": {
            "model": model_name,
            "attention_mode": "sdpa",
            "cublas_ops": False,
        }},
        "3": {"class_type": "Hy3DGenerateMesh", "inputs": {
            "pipeline": ["2", 0],
            "image": ["1", 0],
            "guidance_scale": 5.5,
            "steps": 30,
            "seed": 42,
            "scheduler": "FlowMatchEulerDiscreteScheduler",
            "force_offload": True,
        }},
        "4": {"class_type": "Hy3DVAEDecode", "inputs": {
            "vae": ["2", 1],
            "latents": ["3", 0],
            "box_v": 1.01,
            "octree_resolution": 256,
            "num_chunks": 2000,
            "mc_level": 0.0,
            "mc_algo": "mc",
            "enable_flash_vdm": True,
            "force_offload": True,
        }},
        "5": {"class_type": "Hy3DPostprocessMesh", "inputs": {
            "trimesh": ["4", 0],
            "remove_floaters": True,
            "remove_degenerate_faces": True,
            "reduce_faces": True,
            "max_facenum": 40000,
            "smooth_normals": False,
        }},
        "6": {"class_type": "Hy3DExportMesh", "inputs": {
            "trimesh": ["5", 0],
            "filename_prefix": filename_prefix,
            "file_format": "glb",
            "save_file": True,
        }},
    }


def pick_model_name(object_info: dict) -> str:
    names = object_info.get("Hy3DModelLoader", {}).get("input", {}).get("required", {}).get("model", [[]])[0]
    if isinstance(names, list) and names:
        # prefer the non-fp16? no, prefer what exists; we downloaded fp16
        for n in names:
            if "fp16" in n:
                return n
        return names[0]
    return "hunyuan3d-dit-v2-0-fp16.safetensors"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", default="configs/gpu_batch.json")
    ap.add_argument("--refs", default=".", help="Корінь, де лежить assets/generated/refs")
    ap.add_argument("--out", default=".", help="Корінь для assets/generated/raw")
    ap.add_argument("--url", default="http://127.0.0.1:8188")
    ap.add_argument("--user", default=None)
    ap.add_argument("--password", default=None)
    ap.add_argument("--only", default="")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    mesh_stage = next(s for s in manifest["stages"] if s["id"] == "MESH")
    ref_stage = next(s for s in manifest["stages"] if s["id"] == "REF")
    parts = ref_stage["items"]
    only = {x.strip() for x in args.only.split(",") if x.strip()}
    if only:
        parts = [p for p in parts if p["id"] in only]
    if args.limit:
        parts = parts[: args.limit]

    comfy = Comfy(args.url, args.user, args.password)
    object_info = json.loads(comfy.get_bytes("/object_info").decode("utf-8"))
    model_name = pick_model_name(object_info)
    print(f"MODEL: {model_name}", flush=True)

    out_dir = Path(args.out) / mesh_stage["output_dir"]
    out_dir.mkdir(parents=True, exist_ok=True)

    for idx, part in enumerate(parts):
        pid_name = part["id"]
        dst = out_dir / f"{pid_name}.glb"
        if dst.exists() and dst.stat().st_size > 1000:
            print(f"SKIP {pid_name}", flush=True)
            continue
        ref = Path(args.refs) / ref_stage["output_dir"] / pid_name / "three_quarter.png"
        if not ref.exists():
            print(f"MISSING REF: {ref} - пропускаю", flush=True)
            continue

        uploaded = comfy.upload_image(ref)
        graph = build_graph(uploaded, model_name, f"3D/{pid_name}")
        print(f"GEN [{idx + 1}/{len(parts)}] {pid_name} <- {uploaded}", flush=True)
        resp = comfy.post_json("/prompt", {"prompt": graph})
        prompt_id = resp["prompt_id"]
        hist = comfy.wait_result(prompt_id)

        glb_rel = None
        for node_out in hist.get("outputs", {}).values():
            for path in node_out.get("glb_path", []):
                if isinstance(path, str) and path.lower().endswith(".glb"):
                    glb_rel = path.replace("\\", "/")
        if not glb_rel:
            # fallback: scan output dir listing logic not available; report
            print(f"WARN {pid_name}: GLB не знайдено у виводі: {json.dumps(hist.get('outputs',{}))[:500]}", flush=True)
            continue
        sub, fname = os.path.split(glb_rel)
        q = f"/view?filename={urllib.parse.quote(fname)}&subfolder={urllib.parse.quote(sub)}&type=output"
        dst.write_bytes(comfy.get_bytes(q))
        print(f"SAVED {dst} ({dst.stat().st_size} bytes)", flush=True)

    print("MESH DONE", flush=True)


if __name__ == "__main__":
    main()
