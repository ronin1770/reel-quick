import { describe, expect, it, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, waitFor, cleanup } from "@testing-library/react";
import Step4 from "../app/post-wizard/step-4/page";
import { createDefaultConfig } from "../components/postCreationWizard/config";

const push = vi.fn();
const config = createDefaultConfig();
config.hookTitle.text = "My hook";
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));
vi.mock("next/link", () => ({ default: ({ href, children }: { href: string; children: React.ReactNode }) => <a href={href}>{children}</a> }));
vi.mock("../components/postCreationWizard/PostCreationWizardContext", () => ({ usePostCreationWizard: () => ({ config, videoAsset: { asset_id: "a".repeat(32) }, duration: 10, timings: { hookTitle: { start: 0, end: 2 }, hookDescription: { start: 2, end: 8 }, watermark: { start: 8, end: 10 } } }) }));
vi.mock("../components/postCreationWizard/useReelCapabilities", () => ({ useReelCapabilities: () => ({ demo_site: false, features: { upload: true, render: true, noise_reduction: true, mcp: false } }) }));

describe("wizard generation", () => {
  beforeEach(() => { push.mockClear(); sessionStorage.clear(); localStorage.clear(); });
  afterEach(() => cleanup());
  it("shows a readable message for an older backend schema", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: false, json: async () => ({ detail: [{ loc: ["body", "hookTitle", "position"], msg: "Field required" }] }) }));
    localStorage.setItem("post-creation-wizard-v1", "previous draft");
    render(<Step4 />);
    fireEvent.click(screen.getByRole("button", { name: "Generate Video" }));
    await waitFor(() => expect(screen.getByRole("alert").textContent).toContain("Restart the backend and video worker"));
    expect(localStorage.getItem("post-creation-wizard-v1")).toBe("previous draft");
  });

  it("submits once and redirects to the accepted job", async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ job_id: "job123" }) });
    vi.stubGlobal("fetch", fetchMock);
    localStorage.setItem("post-creation-wizard-v1", "previous draft");
    render(<Step4 />);
    fireEvent.click(screen.getByRole("button", { name: "Generate Video" }));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/videos?job=job123"));
    expect(localStorage.getItem("post-creation-wizard-v1")).toBeNull();
    expect(sessionStorage.getItem("wizard-generate-request")).toBeNull();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const request = fetchMock.mock.calls[0];
    expect(request[0]).toBe("/api/wizard/generate");
    expect(JSON.parse(request[1].body).asset_id).toBe("a".repeat(32));
  });
});
