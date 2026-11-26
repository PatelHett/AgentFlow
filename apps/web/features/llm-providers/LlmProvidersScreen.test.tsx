import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { ProviderApiError, type LlmProvider, type ProviderPreset, type ProvidersApi } from "./api";
import { LlmProvidersScreen } from "./LlmProvidersScreen";

const KEY = "gsk-super-secret-key-1234";

const GROQ: LlmProvider = {
  id: "p1",
  name: "Groq",
  type: "openai_compatible",
  base_url: "https://api.groq.com/openai/v1",
  default_model: "llama-3.3-70b-versatile",
  has_key: true,
  is_default: true,
  enabled: true,
};
const BACKUP: LlmProvider = {
  ...GROQ,
  id: "p2",
  name: "Backup",
  has_key: false,
  is_default: false,
};

const PRESETS: ProviderPreset[] = [
  {
    id: "groq",
    label: "Groq",
    type: "openai_compatible",
    base_url: "https://api.groq.com/openai/v1",
    default_model: "llama-3.3-70b-versatile",
    needs_key: true,
    note: "",
  },
  {
    id: "openrouter",
    label: "OpenRouter",
    type: "openai_compatible",
    base_url: "https://openrouter.ai/api/v1",
    default_model: "meta-llama/llama-3.3-70b-instruct:free",
    needs_key: true,
    note: "",
  },
];

function fakeApi(initial: LlmProvider[] = [GROQ, BACKUP]): ProvidersApi & {
  [K in keyof ProvidersApi]: ReturnType<typeof vi.fn>;
} {
  return {
    list: vi.fn().mockResolvedValue(initial),
    presets: vi.fn().mockResolvedValue(PRESETS),
    create: vi
      .fn()
      .mockImplementation((_org: string, input: { name: string }) =>
        Promise.resolve({ ...GROQ, id: "new", name: input.name, is_default: false }),
      ),
    update: vi.fn().mockResolvedValue(GROQ),
    remove: vi.fn().mockResolvedValue(undefined),
    test: vi.fn().mockResolvedValue({ ok: true, model: "m", latency_ms: 12, error: null }),
  };
}

describe("LlmProvidersScreen", () => {
  it("lists providers with their model, default marker and only whether a key is saved", async () => {
    render(<LlmProvidersScreen organizationId="org" role="admin" api={fakeApi()} />);

    const groq = await screen.findByRole("listitem", { name: "Groq" });
    expect(within(groq).getByText("llama-3.3-70b-versatile")).toBeInTheDocument();
    expect(within(groq).getByText("Default")).toBeInTheDocument();
    expect(within(groq).getByText("key saved")).toBeInTheDocument();
    expect(
      within(screen.getByRole("listitem", { name: "Backup" })).getByText("no key"),
    ).toBeInTheDocument();
  });

  it("is read-only for members who are not Admins or Owners", async () => {
    render(<LlmProvidersScreen organizationId="org" role="editor" api={fakeApi()} />);

    await screen.findByRole("listitem", { name: "Groq" });
    expect(screen.getByText(/only admins and owners/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /add provider/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /delete/i })).not.toBeInTheDocument();
  });

  it("adds a provider from the Groq preset with a write-only key, then clears the key field", async () => {
    const api = fakeApi([]);
    const user = userEvent.setup();
    render(<LlmProvidersScreen organizationId="org" role="owner" api={api} />);

    await user.click(await screen.findByRole("button", { name: /add provider/i }));
    await user.selectOptions(screen.getByLabelText("Preset"), "groq");
    expect(screen.getByLabelText("Base URL")).toHaveValue("https://api.groq.com/openai/v1");
    expect(screen.getByLabelText("Model")).toHaveValue("llama-3.3-70b-versatile");
    const keyField = screen.getByLabelText("API key");
    expect(keyField).toHaveAttribute("type", "password");
    expect(keyField).toHaveAttribute("autocomplete", "off");
    await user.type(keyField, KEY);
    await user.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(api.create).toHaveBeenCalled();
    });
    expect(api.create).toHaveBeenCalledWith(
      "org",
      expect.objectContaining({
        name: "Groq",
        type: "openai_compatible",
        base_url: "https://api.groq.com/openai/v1",
        api_key: KEY,
      }),
    );
    expect(document.body.textContent).not.toContain(KEY); // the key is not shown anywhere
    expect(screen.queryByLabelText("API key")).not.toBeInTheDocument(); // form closed and cleared
  });

  it("lets the model name be edited after choosing a preset", async () => {
    const api = fakeApi([]);
    const user = userEvent.setup();
    render(<LlmProvidersScreen organizationId="org" role="admin" api={api} />);
    await user.click(await screen.findByRole("button", { name: /add provider/i }));
    await user.selectOptions(screen.getByLabelText("Preset"), "openrouter");

    await user.clear(screen.getByLabelText("Model"));
    await user.type(screen.getByLabelText("Model"), "mistralai/mistral-7b-instruct:free");
    await user.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(api.create).toHaveBeenCalledWith(
        "org",
        expect.objectContaining({
          name: "OpenRouter",
          default_model: "mistralai/mistral-7b-instruct:free",
        }),
      );
    });
  });

  it("never prefills the key when editing and only sends one if a new key is typed", async () => {
    const api = fakeApi();
    const user = userEvent.setup();
    render(<LlmProvidersScreen organizationId="org" role="admin" api={api} />);

    await user.click(
      within(await screen.findByRole("listitem", { name: "Groq" })).getByRole("button", {
        name: "Edit",
      }),
    );
    const keyField = screen.getByLabelText("API key");
    expect(keyField).toHaveValue("");
    expect(keyField).toHaveAttribute("placeholder", expect.stringMatching(/key saved/i));
    await user.clear(screen.getByLabelText("Model"));
    await user.type(screen.getByLabelText("Model"), "llama-3.1-8b-instant");
    await user.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(api.update).toHaveBeenCalled();
    });
    const [, id, changes] = api.update.mock.calls[0] as [string, string, Record<string, unknown>];
    expect(id).toBe("p1");
    expect(changes).toMatchObject({ default_model: "llama-3.1-8b-instant" });
    expect(changes).not.toHaveProperty("api_key");
  });

  it("sets a provider as the default", async () => {
    const api = fakeApi();
    const user = userEvent.setup();
    render(<LlmProvidersScreen organizationId="org" role="admin" api={api} />);

    await user.click(
      within(await screen.findByRole("listitem", { name: "Backup" })).getByRole("button", {
        name: "Set default",
      }),
    );

    expect(api.update).toHaveBeenCalledWith("org", "p2", { is_default: true });
  });

  it("deletes a provider only after confirmation", async () => {
    const api = fakeApi();
    const user = userEvent.setup();
    render(<LlmProvidersScreen organizationId="org" role="admin" api={api} />);

    await user.click(
      within(await screen.findByRole("listitem", { name: "Backup" })).getByRole("button", {
        name: "Delete",
      }),
    );
    expect(api.remove).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Confirm delete" }));

    await waitFor(() => {
      expect(api.remove).toHaveBeenCalledWith("org", "p2");
    });
    expect(screen.queryByRole("listitem", { name: "Backup" })).not.toBeInTheDocument();
  });

  it("tests the connection and reports success or the key-free error", async () => {
    const api = fakeApi();
    api.test
      .mockResolvedValueOnce({ ok: true, model: "llama", latency_ms: 42, error: null })
      .mockResolvedValueOnce({ ok: false, model: null, latency_ms: null, error: "rejected (401)" });
    const user = userEvent.setup();
    render(<LlmProvidersScreen organizationId="org" role="admin" api={api} />);
    const groq = await screen.findByRole("listitem", { name: "Groq" });

    await user.click(within(groq).getByRole("button", { name: "Test connection" }));
    expect(await within(groq).findByRole("status")).toHaveTextContent(/connection ok/i);
    await user.click(within(groq).getByRole("button", { name: "Test connection" }));
    await waitFor(() => {
      expect(within(groq).getByRole("status")).toHaveTextContent("rejected (401)");
    });
  });

  it("shows the server's explanation when saving is refused (for example no encryption key)", async () => {
    const api = fakeApi([]);
    api.create.mockRejectedValue(
      new ProviderApiError(503, "AGENTFLOW_ENCRYPTION_KEYS is not set: API keys cannot be stored."),
    );
    const user = userEvent.setup();
    render(<LlmProvidersScreen organizationId="org" role="admin" api={api} />);
    await user.click(await screen.findByRole("button", { name: /add provider/i }));
    await user.selectOptions(screen.getByLabelText("Preset"), "groq");
    await user.type(screen.getByLabelText("API key"), KEY);
    await user.click(screen.getByRole("button", { name: "Save" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("AGENTFLOW_ENCRYPTION_KEYS");
    expect(document.body.textContent).not.toContain(KEY);
  });
});
