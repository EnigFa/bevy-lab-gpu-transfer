#!/usr/bin/env python3
"""Батчева генерація TEX / REF через ComfyUI HTTP API ( gpu.ai, rtx_3090 ).

Запуск на інстансі (веб-консоль) або з локального ПК із проброшеним портом:
  python run_textures.py --stage TEX --url http://127.0.0.1:8188 \
      --manifest configs/gpu_batch.json --out /workspace/bevy-lab

Для TEX: albedo -> безшовний тайл -> normal / roughness / AO.
Для REF: 2 ракурси (front, three_quarter) на частину.
Використовує ТІЛЬКИ вбудовані ноди ComfyUI (CheckpointLoaderSimple,
CLIPTextEncode, EmptyLatentImage, KSampler, VAEDecode, SaveImage).
"""

import argparse
import base64
import io
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

DEFAULT_MANIFEST = "configs/gpu_batch.json"


class Comfy:
    def __init__(self, url: str, user: str | None = None, password: str | None = None):
        self.url = url.rstrip("/")
        self.headers = {"Content-Type": "application/json"}
        if user is not None:
            token = base64.b64encode(f"{user}:{password}".encode()).decode()
            self.headers["Authorization"] = f"Basic {token}"

    def get(self, path: str):
        req = urllib.request.Request(self.url + path, headers=self.headers)
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.read()

    def post(self, path: str, payload: dict):
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(self.url + path, data=data, headers=self.headers, method="POST")
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read().decode("utf-8"))

    def wait_result(self, prompt_id: str, timeout: int = 300):
        t0 = time.time()
        while time.time() - t0 < timeout:
            hist = json.loads(self.get(f"/history/{prompt_id}").decode("utf-8"))
            if prompt_id in hist:
                return hist[prompt_id]
            time.sleep(2)
        raise TimeoutError(f"ComfyUI не завершив prompt {prompt_id} за {timeout} с")

    def view_image(self, filename: str, subfolder: str = "", img_type: str = "output") -> Image.Image:
        q = f"/view?filename={urllib.parse.quote(filename)}&subfolder={urllib.parse.quote(subfolder)}&type={img_type}"
        return Image.open(io.BytesIO(self.get(q))).convert("RGB")


def build_graph(args, positive: str, negative: str, prefix: str, seed: int):
    graph = {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": args.ckpt}},
        "2": {"class_type": "CLIPTextEncode", "inputs": {"text": positive, "clip": ["1", 1]}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"text": negative, "clip": ["1", 1]}},
        "4": {"class_type": "EmptyLatentImage", "inputs": {"width": args.width, "height": args.height, "batch_size": 1}},
        "5": {
            "class_type": "KSampler",
            "inputs": {
                "seed": seed,
                "steps": args.steps,
                "cfg": args.cfg,
                "sampler_name": "euler",
                "scheduler": "normal",
                "denoise": 1.0,
                "model": ["1", 0],
                "positive": ["2", 0],
                "negative": ["3", 0],
                "latent_image": ["4", 0],
            },
        },
        "6": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
        "7": {"class_type": "SaveImage", "inputs": {"images": ["6", 0], "filename_prefix": prefix}},
    }
    if args.use_vae:
        graph["8"] = {"class_type": "VAELoader", "inputs": {"vae_name": args.vae}}
        graph["6"]["inputs"]["vae"] = ["8", 0]
    return graph


def submit_and_fetch(comfy: Comfy, graph: dict):
    resp = comfy.post("/prompt", {"prompt": graph})
    pid = resp["prompt_id"]
    hist = comfy.wait_result(pid)
    for node_out in hist.get("outputs", {}).values():
        for img in node_out.get("images", []):
            return comfy.view_image(img["filename"], img.get("subfolder", ""), img.get("type", "output"))
    raise RuntimeError(f"У відповіді prompt {pid} немає зображення")


def seamless_tile(img: Image.Image) -> Image.Image:
    """Дзеркальна мозаїка 2W×2H + центральний виріз W×H: протилежні краї збігаються."""
    a = np.asarray(img, dtype=np.uint8)
    h, w, _ = a.shape
    top = np.concatenate([a, a[:, ::-1]], axis=1)
    full = np.concatenate([top, top[::-1, :, :]], axis=0)
    y, x = h // 2, w // 2
    return Image.fromarray(full[y:y + h, x:x + w])


def derive_pbr(albedo: Image.Image):
    gray = np.asarray(albedo.convert("L"), dtype=np.float32) / 255.0
    # проста нормаль із градієнтів висоти (Sobel через зсуви)
    gx = np.roll(gray, -1, axis=1) - np.roll(gray, 1, axis=1)
    gy = np.roll(gray, -1, axis=0) - np.roll(gray, 1, axis=0)
    strength = 2.5
    nx, ny, nz = -gx * strength, -gy * strength, np.ones_like(gray)
    norm = np.sqrt(nx * nx + ny * ny + nz * nz)
    normal = np.stack([(nx / norm + 1) * 127.5, (ny / norm + 1) * 127.5, (nz / norm + 1) * 127.5], axis=2)
    normal_img = Image.fromarray(np.clip(normal, 0, 255).astype(np.uint8), "RGB")

    blurred = np.asarray(albedo.convert("L").filter(ImageFilter.GaussianBlur(8)), dtype=np.float32) / 255.0
    rough = np.clip(0.55 + 0.35 * (1.0 - blurred), 0.25, 0.95) * 255.0
    rough_img = Image.fromarray(rough.astype(np.uint8), "L")
    ao = np.clip(0.65 + 0.35 * blurred, 0.0, 1.0) * 255.0
    ao_img = Image.fromarray(ao.astype(np.uint8), "L")
    return normal_img, rough_img, ao_img


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", choices=["TEX", "REF"], required=True)
    ap.add_argument("--manifest", default=DEFAULT_MANIFEST)
    ap.add_argument("--url", default="http://127.0.0.1:8188")
    ap.add_argument("--user", default=None)
    ap.add_argument("--password", default=None)
    ap.add_argument("--out", default="assets")
    ap.add_argument("--ckpt", default="sd_xl_base_1.0.safetensors")
    ap.add_argument("--vae", default="sdxl_vae.safetensors")
    ap.add_argument("--use-vae", action="store_true", help="використати окрему VAELoader (інакше VAE з checkpoint)")
    ap.add_argument("--width", type=int, default=1024)
    ap.add_argument("--height", type=int, default=1024)
    ap.add_argument("--steps", type=int, default=28)
    ap.add_argument("--cfg", type=float, default=6.5)
    ap.add_argument("--seed", type=int, default=4242)
    ap.add_argument("--only", default="", help="кома-розділені id для часткового прогону")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    stage = next(s for s in manifest["stages"] if s["id"] == args.stage)
    items = stage["items"]
    only = {x.strip() for x in args.only.split(",") if x.strip()}
    if only:
        items = [i for i in items if i["id"] in only]
    if args.limit:
        items = items[:args.limit]

    comfy = Comfy(args.url, args.user, args.password)
    out_root = Path(args.out) / stage["output_dir"]
    neg = manifest["negative_common"]
    n_ok = 0

    for idx, item in enumerate(items):
        target = out_root / item["id"]
        target.mkdir(parents=True, exist_ok=True)
        views = stage.get("views", ["albedo"])
        for v_idx, view in enumerate(views):
            dst = target / (f"{view}.png" if args.stage == "REF" else "albedo.png")
            if dst.exists():
                print(f"SKIP {item['id']}/{view}", flush=True)
                continue
            prompt = item["prompt"]
            if args.stage == "REF":
                prompt += ", " + stage["suffix_prompt"].format(view=view.replace("_", " "))
            if args.stage == "TEX":
                prompt += ", tileable seamless repeating pattern, no border, no vignette"
            graph = build_graph(
                args, prompt, neg, f"{args.stage}_{item['id']}_{view}",
                args.seed + idx * 17 + v_idx * 3,
            )
            print(f"GEN [{idx + 1}/{len(items)}] {item['id']}/{view}", flush=True)
            img = submit_and_fetch(comfy, graph)
            if args.stage == "TEX":
                img = seamless_tile(img)
                img.save(target / "albedo.png")
                n, r, ao = derive_pbr(img)
                n.save(target / "normal.png")
                r.save(target / "roughness.png")
                ao.save(target / "ao.png")
            else:
                img.save(dst)
            n_ok += 1

    print(f"DONE: {n_ok} зображень у {out_root}", flush=True)


if __name__ == "__main__":
    main()
