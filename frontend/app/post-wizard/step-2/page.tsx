"use client";

import Link from "next/link";

export default function PostCreationWizardStep2() {
  return (
    <div className="mx-auto w-full max-w-6xl">
      <p className="text-sm font-semibold uppercase tracking-[0.25em] text-soft">Post Creation Wizard · Step 2</p>
      <section className="neon-panel mt-6 rounded-3xl p-7">
        <h1 className="font-display text-3xl font-semibold">Step 2 is coming soon</h1>
        <p className="mt-3 text-muted">Your on-screen text choices are saved for this wizard session.</p>
        <Link href="/post-wizard" className="neon-button neon-button-ghost mt-6">Back to Step 1</Link>
      </section>
    </div>
  );
}
