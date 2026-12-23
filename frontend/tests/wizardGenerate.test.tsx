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

describe("wizard generation", () => {
  beforeEach(() => { push.mockClear(); sessionStorage.clear(); });
  afterEach(() => cleanup());
  it("shows a readable message for an older backend schema", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: false, json: async () => ({ detail: [{ loc: ["body", "hookTitle", "position"], msg: "Field required" }] }) }));
    render(<Step4 />);
    fireEvent.click(screen.getByRole("button", { name: "Generate Video" }));
    await waitFor(() => expect(screen.getByRole("alert").textContent).toContain("Restart the backend and video worker"));
  });

  it("submits once and redirects to the accepted job", async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ job_id: "job123" }) });
    vi.stubGlobal("fetch", fetchMock);
    render(<Step4 />);
    fireEvent.click(screen.getByRole("button", { name: "Generate Video" }));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/videos?job=job123"));
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const request = fetchMock.mock.calls[0];
    expect(request[0]).toBe("/api/wizard/generate");
    expect(JSON.parse(request[1].body).asset_id).toBe("a".repeat(32));
  });
});
