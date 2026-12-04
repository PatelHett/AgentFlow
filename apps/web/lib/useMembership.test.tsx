import { renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type * as ApiClient from "@/lib/apiClient";

const api = vi.hoisted(() => ({ getMe: vi.fn() }));
vi.mock("@/lib/apiClient", async (importOriginal) => ({
  ...(await importOriginal<typeof ApiClient>()),
  getMe: api.getMe,
}));
const router = vi.hoisted(() => ({ replace: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => router }));

import { ApiError } from "@/lib/apiClient";

import { useMembership } from "./useMembership";

const ME = {
  user_id: "u1",
  email: "a@b.c",
  display_name: "A",
  memberships: [{ organization_id: "o1", organization_name: "Acme", role: "editor" }],
};

beforeEach(() => {
  api.getMe.mockReset();
  router.replace.mockReset();
});

describe("useMembership", () => {
  it("starts loading, then gives the first membership and the user id", async () => {
    api.getMe.mockResolvedValue(ME);
    const { result } = renderHook(() => useMembership());
    expect(result.current.status).toBe("loading");
    await waitFor(() => {
      expect(result.current.status).toBe("ready");
    });
    expect(result.current.membership?.organization_id).toBe("o1");
    expect(result.current.userId).toBe("u1");
  });

  it("explains a missing organization", async () => {
    api.getMe.mockResolvedValue({ ...ME, memberships: [] });
    const { result } = renderHook(() => useMembership());
    await waitFor(() => {
      expect(result.current.status).toBe("error");
    });
    expect(result.current.error).toMatch(/not a member of any organization/);
  });

  it("sends a signed-out visitor to the login page", async () => {
    api.getMe.mockRejectedValue(new ApiError(401, "x"));
    renderHook(() => useMembership());
    await waitFor(() => {
      expect(router.replace).toHaveBeenCalledWith("/login");
    });
  });

  it("reports any other failure and can retry", async () => {
    api.getMe.mockRejectedValueOnce(new ApiError(502, "x")).mockResolvedValue(ME);
    const { result } = renderHook(() => useMembership());
    await waitFor(() => {
      expect(result.current.status).toBe("error");
    });
    result.current.retry();
    await waitFor(() => {
      expect(result.current.status).toBe("ready");
    });
  });
});
