import { useState } from "react";
import {
  validateProductCreate,
  type ProductCreateDraft,
  type ProductCreateInput,
} from "../lib/operator";

interface OperatorProductCreateFormProps {
  onCreate: (input: ProductCreateInput) => Promise<void>;
}

const EMPTY_DRAFT: ProductCreateDraft = {
  id: "",
  name: "",
  description: "",
  price: "",
  currency: "",
  active: true,
};

/**
 * New-product form over the operator-only `POST /api/v1/catalog` route.
 * Field validation mirrors the backend contract so a bad draft fails
 * locally; a rejected create keeps the draft and the form open, while a
 * confirmed create clears it and lets the page reload the catalog read
 * (creation seeds an inventory row the form cannot know about).
 */
export function OperatorProductCreateForm({
  onCreate,
}: OperatorProductCreateFormProps) {
  const [draft, setDraft] = useState<ProductCreateDraft>(EMPTY_DRAFT);
  const [fieldError, setFieldError] = useState<string | null>(null);
  const [createError, setCreateError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  async function create() {
    const validated = validateProductCreate(draft);
    if (!validated.ok) {
      setFieldError(validated.error);
      return;
    }
    setFieldError(null);
    setCreateError(null);
    setSaving(true);
    try {
      await onCreate(validated.value);
      setDraft(EMPTY_DRAFT);
    } catch (err) {
      setCreateError(
        err instanceof Error ? err.message : "Could not create the product.",
      );
    } finally {
      setSaving(false);
    }
  }

  return (
    <form
      className="operator-edit-form"
      aria-label="Create product"
      onSubmit={(event) => {
        event.preventDefault();
        void create();
      }}
    >
      <h2>Create product</h2>
      {createError !== null && (
        <p className="alert alert-error" role="alert">
          Could not create the product: {createError}
        </p>
      )}
      {fieldError !== null && (
        <p className="alert alert-error" role="alert">
          {fieldError}
        </p>
      )}
      <div className="field">
        <label htmlFor="new-product-id">Product id</label>
        <input
          id="new-product-id"
          name="new-product-id"
          value={draft.id}
          onChange={(event) => setDraft({ ...draft, id: event.target.value })}
          disabled={saving}
          aria-disabled={saving}
          aria-required="true"
        />
      </div>
      <div className="field">
        <label htmlFor="new-product-name">Product name</label>
        <input
          id="new-product-name"
          name="new-product-name"
          value={draft.name}
          onChange={(event) => setDraft({ ...draft, name: event.target.value })}
          disabled={saving}
          aria-disabled={saving}
          aria-required="true"
        />
      </div>
      <div className="field">
        <label htmlFor="new-product-description">Description</label>
        <input
          id="new-product-description"
          name="new-product-description"
          value={draft.description}
          onChange={(event) =>
            setDraft({ ...draft, description: event.target.value })
          }
          disabled={saving}
          aria-disabled={saving}
        />
      </div>
      <div className="field">
        <label htmlFor="new-product-price">Price</label>
        <input
          id="new-product-price"
          name="new-product-price"
          inputMode="decimal"
          value={draft.price}
          onChange={(event) => setDraft({ ...draft, price: event.target.value })}
          disabled={saving}
          aria-disabled={saving}
        />
      </div>
      <div className="field">
        <label htmlFor="new-product-currency">Currency</label>
        <input
          id="new-product-currency"
          name="new-product-currency"
          value={draft.currency}
          onChange={(event) =>
            setDraft({ ...draft, currency: event.target.value })
          }
          disabled={saving}
          aria-disabled={saving}
          maxLength={3}
        />
      </div>
      <div className="field field-check">
        <input
          id="new-product-active"
          name="new-product-active"
          type="checkbox"
          checked={draft.active}
          onChange={(event) =>
            setDraft({ ...draft, active: event.target.checked })
          }
          disabled={saving}
          aria-disabled={saving}
        />
        <label htmlFor="new-product-active">Active (visible to shoppers)</label>
      </div>
      <p className="cta-row">
        <button
          type="submit"
          className="button button-primary"
          disabled={saving}
          aria-disabled={saving}
          aria-busy={saving}
        >
          {saving ? "Creating\u2026" : "Create product"}
        </button>
      </p>
    </form>
  );
}
