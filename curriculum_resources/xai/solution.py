"""
Visual XAI (Self-Attention & Grad-CAM)
Takes DINOv2's CLS to create the maps
"""

import os

import cv2
import numpy as np
from PIL import Image

import torch
import torch.nn as nn
from torchvision import transforms

def enable_attention_recording(model):
    """
    Wraps the final DINOv2 block attention layer's forward method
    to store the exact 4D self-attention matrix on model.blocks[-1].attn.last_attn.
    """
    attn_layer = model.blocks[-1].attn
    
    if hasattr(attn_layer, 'fused_attn'):
        attn_layer.fused_attn = False
        
    def forward_with_recording(x, *args, **kwargs):
        B, N, C = x.shape
        qkv = attn_layer.qkv(x).reshape(B, N, 3, attn_layer.num_heads, attn_layer.head_dim).permute(2, 0, 3, 1, 4)
        q, k, v = qkv.unbind(0)
        
        q = q * attn_layer.scale
        attn = (q @ k.transpose(-2, -1)).softmax(dim=-1)
        
        # Store exact 4D Attention matrix: [B, num_heads, num_tokens, num_tokens]
        attn_layer.last_attn = attn.detach()
        
        x_out = (attn_layer.attn_drop(attn) @ v).transpose(1, 2).reshape(B, N, C)
        x_out = attn_layer.proj_drop(attn_layer.proj(x_out))
        return x_out

    attn_layer.forward = forward_with_recording

def extract_attention(model, x_tensor, target_size=(518, 518)):
    """ Extracts the [CLS] token self-attention matrix from model.blocks[-1].attn.last_attn """
    with torch.no_grad():
        _ = model(x_tensor)

    attn_layer = model.blocks[-1].attn
    if not hasattr(attn_layer, 'last_attn'):
        raise RuntimeError("Attention recording not initialized. Call enable_attention_recording(model) first.")

    attn = attn_layer.last_attn
    print(f"[XAI Debug] attn shape: {attn.shape}, min: {attn.min().item():.6f}, max: {attn.max().item():.6f}, mean: {attn.mean().item():.6f}")

    if attn.ndim != 4:
        raise ValueError(f"Expected 4D attention tensor [B, heads, N, N], got shape: {attn.shape}")

    # [CLS] attention to the image patches, averaged over heads; skip CLS and any register tokens
    cls_attn = attn[:, :, 0, model.num_prefix_tokens:].mean(dim=1)
    grid_size = int(np.sqrt(cls_attn.shape[-1]))
    attn_map = cls_attn[0].reshape(grid_size, grid_size).detach().cpu().numpy()

    # Min-max normalize raw self-attention map to [0, 1]
    denom = attn_map.max() - attn_map.min()
    if denom > 1e-8:
        attn_map = (attn_map - attn_map.min()) / denom
    else:
        attn_map = np.zeros_like(attn_map)

    return cv2.resize(attn_map, target_size)

def extract_gradcam(model, x_tensor, target_class_idx, target_size=(518,518)):
    """ Computes stable Grad-CAM activations avoiding inline forward/backward race states """
    gradients = []
    activations = []

    def forward_hook(module, input, output):
        activations.append(output)

    def backward_hook(module, grad_input, grad_output):
        gradients.append(grad_output[0])

    # The head reads only CLS, and the last block's output patch tokens never reach it: their gradients are exactly 0
    # and the map came out flat. norm1 feeds the last attention, where CLS reads the patches (pytorch-grad-cam's ViT choice)
    target_layer = model.blocks[-1].norm1
    f_handle = target_layer.register_forward_hook(forward_hook)
    b_handle = target_layer.register_full_backward_hook(backward_hook)

    model.zero_grad()
    x_tensor = x_tensor.detach().clone().requires_grad_(True)
    outputs = model(x_tensor)
    
    score = outputs[0, target_class_idx]
    score.backward()
    
    f_handle.remove()
    b_handle.remove()

    if not gradients or not activations:
        return np.zeros(target_size, dtype=np.float32)

    grads = gradients[0].detach().cpu().numpy()[0] 
    acts = activations[0].detach().cpu().numpy()[0] 

    patch_grads = grads[model.num_prefix_tokens:, :]
    patch_acts = acts[model.num_prefix_tokens:, :]

    # Standard ViT Grad-CAM Math
    weights = np.mean(patch_grads, axis=0)
    cam = np.sum(patch_acts * weights, axis=-1)
    cam = np.maximum(cam, 0)

    grid_size = int(np.sqrt(len(cam)))
    cam_2d = cam.reshape(grid_size, grid_size)

    denom = cam_2d.max() - cam_2d.min()
    if denom > 1e-8:
        cam_normalized = (cam_2d - cam_2d.min()) / denom
    else:
        cam_normalized = np.zeros_like(cam_2d)

    return cv2.resize(cam_normalized, target_size)

def generate_heatmap_overlay(orig_img_path, heatmap, target_size = (518, 518)):
    orig_img = cv2.imread(orig_img_path)
    orig_img = cv2.resize(orig_img, target_size)
    heatmap_uint8 = np.uint8(255 * heatmap)
    colored_heatmap = cv2.applyColorMap(heatmap_uint8, cv2.COLORMAP_JET)
    return cv2.addWeighted(orig_img, 0.6, colored_heatmap, 0.4, 0)

def run_batch(image_paths, config, stage=None, previous_results_list=None):
    device = config.execution.device
    output_dir = config.output.directory

    attention_dir = os.path.join(output_dir, "images", "attention")
    gradcam_dir = os.path.join(output_dir, "images", "gradcam")
    os.makedirs(attention_dir, exist_ok=True)
    os.makedirs(gradcam_dir, exist_ok=True)

    from curriculum_resources.classification.solution import get_dino_model
    model_path = stage.model_path
    model, class_names = get_dino_model(model_path, device)
    
    if model is None:
        return [{"xai_status": "Skipped (No model loaded)"} for _ in image_paths]
    
    model.eval()
    
    # Enable direct 4D attention recording on DINOv2 last block
    enable_attention_recording(model)

    transform = transforms.Compose([
        transforms.Resize((config.execution.image_size, config.execution.image_size)),
        transforms.ToTensor()
    ])

    batch_outputs = []
    for i, img_path in enumerate(image_paths):
        base_name = os.path.splitext(os.path.basename(img_path))[0]
        raw_img = Image.open(img_path).convert("RGB")
        x_tensor = transform(raw_img).unsqueeze(0).to(device)

        # 1. Self-Attention Map
        attn_heatmap = extract_attention(model, x_tensor)
        attn_overlay = generate_heatmap_overlay(img_path, attn_heatmap)
        attn_save_path = os.path.join(attention_dir, f"{base_name}_attention.png")
        cv2.imwrite(attn_save_path, attn_overlay)

        # 2. Grad-CAM Map
        predicted_class_name = previous_results_list[i].get("predicted_class", "") if previous_results_list else ""
        target_cls = class_names.index(predicted_class_name) if (class_names and predicted_class_name in class_names) else 0
        
        gradcam_heatmap = extract_gradcam(model, x_tensor, target_class_idx=target_cls)
        gradcam_overlay = generate_heatmap_overlay(img_path, gradcam_heatmap)
        gradcam_save_path = os.path.join(gradcam_dir, f"{base_name}_gradcam.png")
        cv2.imwrite(gradcam_save_path, gradcam_overlay)

        batch_outputs.append({
            "attention_map_path": attn_save_path,
            "gradcam_map_path": gradcam_save_path,
            "peak_attention_intensity": float(np.max(attn_heatmap))
        })

    return batch_outputs