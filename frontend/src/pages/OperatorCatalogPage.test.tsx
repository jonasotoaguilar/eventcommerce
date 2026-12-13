// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { OperatorCatalogPage } from "./OperatorCatalogPage";
import { ApiError } from "../lib/api-client";

const api = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  patch: vi.fn(),
}));

vi.mock("../auth/session", () => ({ useAuth: () => ({ api }) }));

const existingRow = {
  product_id: "prod-1",
  name: "Existing mug",
  description: null,
  price: "9.50",
  currency: "USD",
  active: true,
  available_quantity: 4,
  reserved_quantity: 0,
};

const createdRow = {
  product_id: "prod-2",
  name: "Desk lamp",
  description: null,
  price: "42.00",
  currency: "USD",
  active: true,
  available_quantity: 0,
  reserved_quantity: 0,
};

const createdResponse = {
  id: "prod-2",
  name: "Desk lamp",
  description: "Warm light",
  price: "42.00",
  currency: "USD",
  active: true,
  created_at: "2026-01-01T00:00:00+00:00",
  updated_at: "2026-01-01T00:00:00+00:00",
};

beforeEach(() => {
  api.get.mockReset();
  api.post.mockReset();
  api.patch.mockReset();
});

afterEach(() => {
  cleanup();
});

async function fillNewProduct(overrides: Record<string, string> = {}) {
  const user = userEvent.setup();
  const values = {
    "Product id": "prod-2",
    "Product name": "Desk lamp",
    Description: "Warm light",
    Price: "42.00",
    Currency: "usd",
    ...overrides,
  };
  for (const [label, value] of Object.entries(values)) {
    if (value.length > 0) await user.type(screen.getByLabelText(label), value);
  }
  return user;
}

describe("OperatorCatalogPage", () => {
  it("loads the catalog into the operator table", async () => {
    api.get.mockResolvedValueOnce([existingRow]);
    render(<OperatorCatalogPage />);

    expect(await screen.findByText("Existing mug")).toBeTruthy();
    expect(api.get).toHaveBeenCalledWith("/operator/catalog");
  });

  it("creates a product through the operator route and shows it in the catalog", async () => {
    api.get.mockResolvedValueOnce([]).mockResolvedValueOnce([createdRow]);
    api.post.mockResolvedValueOnce(createdResponse);
    render(<OperatorCatalogPage />);
    expect(await screen.findByText("No catalog entries")).toBeTruthy();

    const user = await fillNewProduct();
    await user.click(screen.getByRole("button", { name: "Create product" }));

    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith("/catalog", {
        id: "prod-2",
        name: "Desk lamp",
        description: "Warm light",
        price: "42.00",
        currency: "USD",
        active: true,
      }),
    );
    expect(await screen.findByText("Desk lamp")).toBeTruthy();
    expect(
      screen.getByText("Product Desk lamp created."),
    ).toBeTruthy();
  });

  it("rejects an empty create form without calling the API", async () => {
    api.get.mockResolvedValueOnce([]);
    render(<OperatorCatalogPage />);
    expect(await screen.findByText("No catalog entries")).toBeTruthy();

    await userEvent.setup().click(screen.getByRole("button", { name: "Create product" }));

    expect(screen.getByRole("alert").textContent).toBe("Product id is required.");
    expect(api.post).not.toHaveBeenCalled();
  });

  it("keeps the draft and reports a create failure", async () => {
    api.get.mockResolvedValueOnce([]);
    api.post.mockRejectedValueOnce(new ApiError(409, "Product prod-2 already exists"));
    render(<OperatorCatalogPage />);
    expect(await screen.findByText("No catalog entries")).toBeTruthy();

    const user = await fillNewProduct();
    await user.click(screen.getByRole("button", { name: "Create product" }));

    await waitFor(() =>
      expect(screen.getByRole("alert").textContent).toBe(
        "Could not create the product: Product prod-2 already exists",
      ),
    );
    expect(
      (screen.getByLabelText("Product name") as HTMLInputElement).value,
    ).toBe("Desk lamp");
    expect(api.get).toHaveBeenCalledTimes(1);
  });
});
