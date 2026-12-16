"use client";

import Link from "next/link";
import { useState } from "react";
import { usePostCreationWizard, type WizardVideoAsset } from "@/components/postCreationWizard/PostCreationWizardContext";

const MAX_BYTES = 1_000_000_000;
const VIDEO_TYPES = ["video/mp4", "video/webm", "video/quicktime"];

export default function PostCreationWizardStep2() {
  const { videoAsset, setVideoAsset } = usePostCreationWizard();
  const [file, setFile] = useState<File | null>(null);
  const [progress, setProgress] = useState<number | null>(null);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState("");

  const selectFile = (candidate: File | null) => {
    setError("");
    setFile(null);
    if (!candidate) return;
    if (!VIDEO_TYPES.includes(candidate.type)) return setError("Choose an MP4, WebM, or MOV video.");
    if (candidate.size === 0) return setError("Choose a nonempty video.");
    if (candidate.size > MAX_BYTES) return setError("Video must be 1,000 MB or smaller.");
    setFile(candidate);
  };

  const upload = () => {
    if (!file || uploading) return;
    const xhr = new XMLHttpRequest();
    setUploading(true);
    setProgress(0);
    setError("");
    xhr.open("POST", "/api/wizard/video-assets");
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable) setProgress(Math.round(event.loaded / event.total * 100));
    };
    xhr.onload = () => {
      setUploading(false);
      if (xhr.status === 201) {
        const asset = JSON.parse(xhr.responseText) as WizardVideoAsset;
        setVideoAsset(asset);
        setFile(null);
        setProgress(null);
      } else {
        let message = "Upload failed. Please retry.";
        try { message = JSON.parse(xhr.responseText).detail || message; } catch { /* Keep fallback. */ }
        setError(message);
      }
    };
    xhr.onerror = () => { setUploading(false); setError("Upload failed. Please retry."); };
    const form = new FormData();
    form.append("file", file);
    xhr.send(form);
  };

  return (
    <div className="mx-auto w-full max-w-6xl">
      <p className="text-sm font-semibold uppercase tracking-[0.25em] text-soft">Post Creation Wizard · Step 2</p>
      <h1 className="mt-2 font-display text-3xl font-semibold">Video upload</h1>
      <section className="neon-panel mt-6 rounded-3xl p-7">
        <label htmlFor="wizard-video-file" className="mb-3 block font-semibold">Select video to upload (max 1,000 MB)</label>
        <input id="wizard-video-file" type="file" accept="video/mp4,video/webm,video/quicktime,.mp4,.webm,.mov" disabled={uploading} onChange={(event) => selectFile(event.target.files?.[0] ?? null)} className="neon-input" />
        {file && <p className="mt-3 text-sm">{file.name} · {(file.size / 1_000_000).toFixed(1)} MB</p>}
        {error && <p role="alert" className="mt-3 text-sm" style={{ color: "var(--error-text)" }}>{error}</p>}
        {uploading && <p role="status" className="mt-3 text-sm">Uploading: {progress ?? 0}%</p>}
        <button type="button" onClick={upload} disabled={!file || uploading} className="neon-button neon-button-primary mt-4">{videoAsset ? "Replace video" : "Upload"}</button>
      </section>
      {videoAsset && <section className="neon-panel mt-6 rounded-3xl p-7">
        <h2 className="font-display text-xl font-semibold">Preview</h2>
        <p className="mt-2 text-sm text-soft">{videoAsset.file_name}</p>
        <video key={videoAsset.asset_id} controls preload="metadata" src={videoAsset.preview_url} className="mx-auto mt-4 max-h-[70vh] max-w-full" />
      </section>}
      <div className="mt-6 flex justify-between"><Link href="/post-wizard" className="neon-button neon-button-ghost">Back</Link></div>
    </div>
  );
}
