// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import type { SessionStatus } from "../auth/session";
import type { SessionUser } from "../lib/auth";
import { OperatorRoute } from "./OperatorRoute";
import { ProtectedRoute } from "./ProtectedRoute";

type MockAuth = { status: SessionStatus; user: SessionUser | null };

const auth = vi.hoisted(() => ({
  value: { status: "anonymous", user: null } as MockAuth,
}));

vi.mock("../auth/session", () => ({ useAuth: () => auth.value }));

function signIn(role: "shopper" | "operator" | null) {
  auth.value =
    role === null
      ? { status: "anonymous", user: null }
      : {
          status: "authenticated",
          user: { user_id: `${role}-1`, email: `${role}@example.com`, role },
        };
}

/** Stand-in for /login that surfaces the preserved `state.next` path. */
function LoginProbe() {
  const location = useLocation();
  const state = location.state as { next?: string } | null;
  return <p>login screen next={state?.next ?? "none"}</p>;
}

function renderGuarded(
  guard: (children: React.JSX.Element) => React.JSX.Element,
  path: string,
  content: string,
) {
  render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path={path} element={guard(<p>{content}</p>)} />
        <Route path="/login" element={<LoginProbe />} />
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => {
  cleanup();
});

describe("ProtectedRoute", () => {
  it("sends an anonymous shopper to /login with the attempted path", () => {
    signIn(null);
    renderGuarded((children) => <ProtectedRoute>{children}</ProtectedRoute>, "/cart", "cart page");

    expect(screen.getByText("login screen next=/cart")).toBeTruthy();
    expect(screen.queryByText("cart page")).toBeNull();
  });

  it("renders the page for an authenticated shopper", () => {
    signIn("shopper");
    renderGuarded((children) => <ProtectedRoute>{children}</ProtectedRoute>, "/cart", "cart page");

    expect(screen.getByText("cart page")).toBeTruthy();
    expect(screen.queryByText(/login screen/)).toBeNull();
  });

  it("shows the session check while the session loads", () => {
    auth.value = { status: "loading", user: null };
    renderGuarded((children) => <ProtectedRoute>{children}</ProtectedRoute>, "/cart", "cart page");

    expect(screen.getByRole("status").textContent).toBe("Checking your session…");
    expect(screen.queryByText("cart page")).toBeNull();
  });
});

describe("OperatorRoute", () => {
  const operator = (children: React.JSX.Element) => <OperatorRoute>{children}</OperatorRoute>;

  it("sends an anonymous visitor to /login with the attempted path", () => {
    signIn(null);
    renderGuarded(operator, "/operator/catalog", "operator console");

    expect(screen.getByText("login screen next=/operator/catalog")).toBeTruthy();
    expect(screen.queryByText("operator console")).toBeNull();
  });

  it("rejects a signed-in shopper instead of rendering the console", () => {
    signIn("shopper");
    renderGuarded(operator, "/operator/catalog", "operator console");

    expect(screen.getByRole("alert").textContent).toBe(
      "This area is for store operators. Your account does not have operator access.",
    );
    expect(screen.queryByText("operator console")).toBeNull();
    expect(screen.queryByText(/login screen/)).toBeNull();
  });

  it("renders the console for an operator", () => {
    signIn("operator");
    renderGuarded(operator, "/operator/catalog", "operator console");

    expect(screen.getByText("operator console")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("shows the operator session check while the session loads", () => {
    auth.value = { status: "loading", user: null };
    renderGuarded(operator, "/operator/catalog", "operator console");

    expect(screen.getByRole("status").textContent).toBe(
      "Checking your operator session…",
    );
    expect(screen.queryByText("operator console")).toBeNull();
  });
});
