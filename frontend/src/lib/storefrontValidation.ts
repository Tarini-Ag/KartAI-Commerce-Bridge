const PHONE_PATTERN = /^\+?[0-9]{7,15}$/;
const EMAIL_PATTERN = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

export interface CheckoutFormValues {
  name: string;
  phone: string;
  email: string;
  deliveryAddress: string;
}

export type CheckoutFieldName = keyof CheckoutFormValues;
export type CheckoutFieldErrors = Partial<Record<CheckoutFieldName, string>>;

export function normalizeBuyerPhone(raw: string): string {
  return raw.trim().replace(/[\s().-]+/g, "");
}

export function normalizeBuyerEmail(raw: string): string | null {
  const cleaned = raw.trim().toLowerCase();
  return cleaned || null;
}

export function validateCheckoutField(
  field: CheckoutFieldName,
  values: CheckoutFormValues
): string | null {
  switch (field) {
    case "name": {
      const cleaned = values.name.trim();
      if (!cleaned) {
        return "Full name is required.";
      }
      if (cleaned.length > 255) {
        return "Full name must be 255 characters or fewer.";
      }
      return null;
    }
    case "phone": {
      const trimmed = values.phone.trim();
      if (!trimmed) {
        return "Phone number is required.";
      }
      const compact = normalizeBuyerPhone(trimmed);
      if (compact.length > 32 || !PHONE_PATTERN.test(compact)) {
        return "Enter 7 to 15 digits with an optional leading '+' (e.g. +91 9876543210).";
      }
      return null;
    }
    case "email": {
      const cleaned = normalizeBuyerEmail(values.email);
      if (cleaned === null) {
        return null;
      }
      if (cleaned.length > 320 || !EMAIL_PATTERN.test(cleaned)) {
        return "Enter a valid email address (e.g. you@example.com), or leave it blank.";
      }
      return null;
    }
    case "deliveryAddress": {
      const cleaned = values.deliveryAddress.trim();
      if (!cleaned) {
        return "Delivery address is required.";
      }
      if (cleaned.length > 1000) {
        return "Delivery address must be 1000 characters or fewer.";
      }
      return null;
    }
  }
}

export function validateCheckoutFields(
  values: CheckoutFormValues
): CheckoutFieldErrors {
  const errors: CheckoutFieldErrors = {};
  const order: CheckoutFieldName[] = [
    "name",
    "phone",
    "email",
    "deliveryAddress",
  ];
  for (const field of order) {
    const message = validateCheckoutField(field, values);
    if (message) {
      errors[field] = message;
    }
  }
  return errors;
}

export function buildCheckoutSignature(params: {
  storeId: string;
  values: CheckoutFormValues;
  items: Array<{ product_id: string; quantity: number }>;
}): string {
  const sortedItems = [...params.items]
    .map((item) => ({ product_id: item.product_id, quantity: item.quantity }))
    .sort((a, b) => a.product_id.localeCompare(b.product_id));

  return JSON.stringify({
    storeId: params.storeId,
    name: params.values.name.trim(),
    phone: normalizeBuyerPhone(params.values.phone),
    email: normalizeBuyerEmail(params.values.email),
    deliveryAddress: params.values.deliveryAddress.trim(),
    items: sortedItems,
  });
}
