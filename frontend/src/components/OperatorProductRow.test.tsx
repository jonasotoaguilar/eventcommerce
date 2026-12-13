// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { OperatorProductRow } from "./OperatorProductRow";

const product = {
  product_id: "prod-1",
  name: "Existing mug",
  description: null,
  price: "9.50",
  currency: "USD",
  active: true,
  available_quantity: 4,
  reserved_quantity: 0,
};

afterEach(() => {
  cleanup();
});

/** Preserved behavior: the inline editor still saves only the changed fields. */
describe("OperatorProductRow", () => {
  it("saves only the fields that changed", async () => {
    const onSave = vi.fn(async () => {});
    const onAdjust = vi.fn(async () => ({
      product_id: "prod-1",
      available_quantity: 4,
      reserved_quantity: 0,
    }));
    render(
      <table>
        <tbody>
          <OperatorProductRow
            product={product}
            onSave={onSave}
            onAdjust={onAdjust}
          />
        </tbody>
      </table>,
    );

    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Edit" }));
    const nameInput = screen.getByLabelText("Name");
    await user.clear(nameInput);
    await user.type(nameInput, "Renamed mug");
    await user.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() =>
      expect(onSave).toHaveBeenCalledWith("prod-1", { name: "Renamed mug" }),
    );
  });
});
