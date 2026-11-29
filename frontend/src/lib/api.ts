import type {
  Customer,
  CustomerCreate,
  CustomerListResponse,
  CustomerUpdate,
  DbHealthResponse,
  DemoStoreInfo,
  HealthResponse,
  InventoryCreate,
  InventoryItem,
  InventoryListResponse,
  InventoryUpdate,
  Order,
  OrderItem,
  OrderListResponse,
  OrderStatus,
  OrderUpdate,
  Product,
  ProductCreate,
  ProductListResponse,
  ProductUpdate,
  SellerAssistantChatRequest,
  SellerAssistantChatResponse,
  SimulatorConversationDetailResponse,
  SimulatorConversationListResponse,
  SimulatorMessageExchangeResponse,
  StockStatus,
  StorefrontCheckoutRequest,
  StorefrontCheckoutResponse,
} from "./types";

export const API_URL = (
  process.env.NEXT_PUBLIC_API_URL ||
  process.env.NEXT_PUBLIC_API_BASE_URL ||
  "http://127.0.0.1:8000"
).replace(/\/+$/, "");

export class ApiError extends Error {
  status: number;
  details: unknown;

  constructor(message: string, status: number, details?: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.details = details;
  }
}

function extractErrorMessage(payload: unknown, fallbackStatus: number): string {
  if (payload && typeof payload === "object" && "detail" in payload) {
    const detail = (payload as { detail: unknown }).detail;
    if (typeof detail === "string" && detail.trim()) {
      return detail;
    }
    if (Array.isArray(detail) && detail.length > 0) {
      const messages = detail
        .map((entry) => {
          if (entry && typeof entry === "object" && "msg" in entry) {
            const msg = String((entry as { msg: unknown }).msg);
            const loc = Array.isArray((entry as { loc?: unknown[] }).loc)
              ? (entry as { loc: unknown[] }).loc.slice(1).join(".")
              : "";
            return loc ? `${loc}: ${msg}` : msg;
          }
          return null;
        })
        .filter((item): item is string => Boolean(item));
      if (messages.length > 0) {
        return messages.join("; ");
      }
    }
  }
  return `Request failed with HTTP ${fallbackStatus}`;
}

function buildQuery(
  params: Record<string, string | number | boolean | null | undefined>
): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== "") {
      search.set(key, String(value));
    }
  }
  const encoded = search.toString();
  return encoded ? `?${encoded}` : "";
}

async function requestJson<T>(
  path: string,
  options: {
    method?: "GET" | "POST" | "PATCH" | "DELETE";
    body?: unknown;
    signal?: AbortSignal;
  } = {}
): Promise<T> {
  const { method = "GET", body, signal } = options;
  const headers: Record<string, string> = {};
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
  }

  let response: Response;
  try {
    response = await fetch(`${API_URL}${path}`, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
      cache: "no-store",
      signal,
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") {
      throw error;
    }
    throw new ApiError(
      `Unable to connect to backend at ${API_URL}. Verify the FastAPI server is running.`,
      0,
      error
    );
  }

  let parsed: unknown = null;
  const contentType = response.headers.get("content-type") || "";
  if (contentType.includes("application/json")) {
    try {
      parsed = await response.json();
    } catch {
      parsed = null;
    }
  }

  if (!response.ok) {
    throw new ApiError(extractErrorMessage(parsed, response.status), response.status, parsed);
  }

  return parsed as T;
}

export async function getHealth(signal?: AbortSignal): Promise<{
  payload: HealthResponse;
  latencyMs: number;
}> {
  const started = performance.now();
  const payload = await requestJson<HealthResponse>("/health", { signal });
  return {
    payload,
    latencyMs: Math.max(1, Math.round(performance.now() - started)),
  };
}

export function getDbHealth(signal?: AbortSignal): Promise<DbHealthResponse> {
  return requestJson<DbHealthResponse>("/health/db", { signal });
}

export async function getDemoStore(
  signal?: AbortSignal
): Promise<DemoStoreInfo | null> {
  try {
    return await requestJson<DemoStoreInfo>("/api/v1/demo-store", { signal });
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) {
      return null;
    }
    throw error;
  }
}

export function listProducts(
  params: {
    storeId: string;
    search?: string;
    category?: string;
    isActive?: boolean;
    page?: number;
    pageSize?: number;
  },
  signal?: AbortSignal
): Promise<ProductListResponse> {
  const qs = buildQuery({
    store_id: params.storeId,
    search: params.search?.trim() || undefined,
    category: params.category?.trim() || undefined,
    is_active: params.isActive,
    page: params.page ?? 1,
    page_size: params.pageSize ?? 20,
  });
  return requestJson<ProductListResponse>(`/api/v1/products${qs}`, { signal });
}

export function getProduct(
  storeId: string,
  productId: string,
  signal?: AbortSignal
): Promise<Product> {
  const qs = buildQuery({ store_id: storeId });
  return requestJson<Product>(`/api/v1/products/${productId}${qs}`, { signal });
}

export function createProduct(payload: ProductCreate): Promise<Product> {
  return requestJson<Product>("/api/v1/products", {
    method: "POST",
    body: payload,
  });
}

export function updateProduct(
  storeId: string,
  productId: string,
  payload: ProductUpdate
): Promise<Product> {
  const qs = buildQuery({ store_id: storeId });
  return requestJson<Product>(`/api/v1/products/${productId}${qs}`, {
    method: "PATCH",
    body: payload,
  });
}

export function deactivateProduct(
  storeId: string,
  productId: string
): Promise<Product> {
  const qs = buildQuery({ store_id: storeId });
  return requestJson<Product>(`/api/v1/products/${productId}${qs}`, {
    method: "DELETE",
  });
}

export function listInventory(
  params: {
    storeId: string;
    stockStatus?: StockStatus;
    lowStockOnly?: boolean;
    productId?: string;
    page?: number;
    pageSize?: number;
  },
  signal?: AbortSignal
): Promise<InventoryListResponse> {
  const qs = buildQuery({
    store_id: params.storeId,
    stock_status: params.stockStatus,
    low_stock_only: params.lowStockOnly,
    product_id: params.productId,
    page: params.page ?? 1,
    page_size: params.pageSize ?? 20,
  });
  return requestJson<InventoryListResponse>(`/api/v1/inventory${qs}`, { signal });
}

export function getInventoryByProduct(
  storeId: string,
  productId: string,
  signal?: AbortSignal
): Promise<InventoryItem> {
  const qs = buildQuery({ store_id: storeId });
  return requestJson<InventoryItem>(
    `/api/v1/inventory/product/${productId}${qs}`,
    { signal }
  );
}

export function createInventory(payload: InventoryCreate): Promise<InventoryItem> {
  return requestJson<InventoryItem>("/api/v1/inventory", {
    method: "POST",
    body: payload,
  });
}

export function updateInventory(
  storeId: string,
  inventoryId: string,
  payload: InventoryUpdate
): Promise<InventoryItem> {
  const qs = buildQuery({ store_id: storeId });
  return requestJson<InventoryItem>(`/api/v1/inventory/${inventoryId}${qs}`, {
    method: "PATCH",
    body: payload,
  });
}

export function listOrders(
  params: {
    storeId: string;
    customerId?: string;
    channelId?: string;
    status?: OrderStatus;
    search?: string;
    page?: number;
    pageSize?: number;
  },
  signal?: AbortSignal
): Promise<OrderListResponse> {
  const qs = buildQuery({
    store_id: params.storeId,
    customer_id: params.customerId,
    channel_id: params.channelId,
    status: params.status,
    search: params.search?.trim() || undefined,
    page: params.page ?? 1,
    page_size: params.pageSize ?? 20,
  });
  return requestJson<OrderListResponse>(`/api/v1/orders${qs}`, { signal });
}

export function getOrder(
  storeId: string,
  orderId: string,
  signal?: AbortSignal
): Promise<Order> {
  const qs = buildQuery({ store_id: storeId });
  return requestJson<Order>(`/api/v1/orders/${orderId}${qs}`, { signal });
}

export function getOrderItems(
  storeId: string,
  orderId: string,
  signal?: AbortSignal
): Promise<OrderItem[]> {
  const qs = buildQuery({ store_id: storeId });
  return requestJson<OrderItem[]>(`/api/v1/orders/${orderId}/items${qs}`, {
    signal,
  });
}

export function updateOrder(
  storeId: string,
  orderId: string,
  payload: OrderUpdate
): Promise<Order> {
  const qs = buildQuery({ store_id: storeId });
  return requestJson<Order>(`/api/v1/orders/${orderId}${qs}`, {
    method: "PATCH",
    body: payload,
  });
}

export function listCustomers(
  params: {
    storeId: string;
    search?: string;
    name?: string;
    phone?: string;
    email?: string;
    page?: number;
    pageSize?: number;
  },
  signal?: AbortSignal
): Promise<CustomerListResponse> {
  const qs = buildQuery({
    store_id: params.storeId,
    search: params.search?.trim() || undefined,
    name: params.name?.trim() || undefined,
    phone: params.phone?.trim() || undefined,
    email: params.email?.trim() || undefined,
    page: params.page ?? 1,
    page_size: params.pageSize ?? 20,
  });
  return requestJson<CustomerListResponse>(`/api/v1/customers${qs}`, { signal });
}

export function getCustomer(
  storeId: string,
  customerId: string,
  signal?: AbortSignal
): Promise<Customer> {
  const qs = buildQuery({ store_id: storeId });
  return requestJson<Customer>(`/api/v1/customers/${customerId}${qs}`, {
    signal,
  });
}

export function createCustomer(payload: CustomerCreate): Promise<Customer> {
  return requestJson<Customer>("/api/v1/customers", {
    method: "POST",
    body: payload,
  });
}

export function updateCustomer(
  storeId: string,
  customerId: string,
  payload: CustomerUpdate
): Promise<Customer> {
  const qs = buildQuery({ store_id: storeId });
  return requestJson<Customer>(`/api/v1/customers/${customerId}${qs}`, {
    method: "PATCH",
    body: payload,
  });
}

export function submitStorefrontCheckout(
  payload: StorefrontCheckoutRequest,
  signal?: AbortSignal
): Promise<StorefrontCheckoutResponse> {
  return requestJson<StorefrontCheckoutResponse>("/api/v1/storefront/checkout", {
    method: "POST",
    body: payload,
    signal,
  });
}

export function sendSellerAssistantMessage(
  payload: SellerAssistantChatRequest,
  signal?: AbortSignal
): Promise<SellerAssistantChatResponse> {
  return requestJson<SellerAssistantChatResponse>(
    "/api/v1/assistant/seller/chat",
    {
      method: "POST",
      body: payload,
      signal,
    }
  );
}

export function listWhatsAppSimulatorConversations(
  storeId: string,
  signal?: AbortSignal
): Promise<SimulatorConversationListResponse> {
  const qs = buildQuery({ store_id: storeId });
  return requestJson<SimulatorConversationListResponse>(
    `/api/v1/simulator/whatsapp/conversations${qs}`,
    { signal }
  );
}

export function startWhatsAppSimulatorConversation(
  payload: { store_id: string; name: string; phone: string },
  signal?: AbortSignal
): Promise<SimulatorConversationDetailResponse> {
  return requestJson<SimulatorConversationDetailResponse>(
    "/api/v1/simulator/whatsapp/conversations",
    {
      method: "POST",
      body: payload,
      signal,
    }
  );
}

export function getWhatsAppSimulatorConversation(
  storeId: string,
  conversationId: string,
  signal?: AbortSignal
): Promise<SimulatorConversationDetailResponse> {
  const qs = buildQuery({ store_id: storeId });
  return requestJson<SimulatorConversationDetailResponse>(
    `/api/v1/simulator/whatsapp/conversations/${conversationId}${qs}`,
    { signal }
  );
}

export function sendWhatsAppSimulatorMessage(
  conversationId: string,
  payload: { store_id: string; message: string },
  signal?: AbortSignal
): Promise<SimulatorMessageExchangeResponse> {
  return requestJson<SimulatorMessageExchangeResponse>(
    `/api/v1/simulator/whatsapp/conversations/${conversationId}/messages`,
    {
      method: "POST",
      body: payload,
      signal,
    }
  );
}

export function checkWhatsAppSimulatorStock(
  conversationId: string,
  payload: { store_id: string; product_id: string; quantity: number },
  signal?: AbortSignal
): Promise<SimulatorMessageExchangeResponse> {
  return requestJson<SimulatorMessageExchangeResponse>(
    `/api/v1/simulator/whatsapp/conversations/${conversationId}/check-stock`,
    {
      method: "POST",
      body: payload,
      signal,
    }
  );
}

export function confirmWhatsAppSimulatorOrder(
  conversationId: string,
  payload: {
    store_id: string;
    checkout_token: string;
    product_id: string;
    quantity: number;
    delivery_address: string;
  },
  signal?: AbortSignal
): Promise<SimulatorMessageExchangeResponse> {
  return requestJson<SimulatorMessageExchangeResponse>(
    `/api/v1/simulator/whatsapp/conversations/${conversationId}/confirm-order`,
    {
      method: "POST",
      body: payload,
      signal,
    }
  );
}

export function listInstagramSimulatorConversations(
  storeId: string,
  signal?: AbortSignal
): Promise<SimulatorConversationListResponse> {
  const qs = buildQuery({ store_id: storeId });
  return requestJson<SimulatorConversationListResponse>(
    `/api/v1/simulator/instagram/conversations${qs}`,
    { signal }
  );
}

export function startInstagramSimulatorConversation(
  payload: {
    store_id: string;
    instagram_handle: string;
    name?: string | null;
    phone?: string | null;
  },
  signal?: AbortSignal
): Promise<SimulatorConversationDetailResponse> {
  return requestJson<SimulatorConversationDetailResponse>(
    "/api/v1/simulator/instagram/conversations",
    {
      method: "POST",
      body: payload,
      signal,
    }
  );
}

export function getInstagramSimulatorConversation(
  storeId: string,
  conversationId: string,
  signal?: AbortSignal
): Promise<SimulatorConversationDetailResponse> {
  const qs = buildQuery({ store_id: storeId });
  return requestJson<SimulatorConversationDetailResponse>(
    `/api/v1/simulator/instagram/conversations/${conversationId}${qs}`,
    { signal }
  );
}

export function sendInstagramSimulatorMessage(
  conversationId: string,
  payload: { store_id: string; message: string },
  signal?: AbortSignal
): Promise<SimulatorMessageExchangeResponse> {
  return requestJson<SimulatorMessageExchangeResponse>(
    `/api/v1/simulator/instagram/conversations/${conversationId}/messages`,
    {
      method: "POST",
      body: payload,
      signal,
    }
  );
}

export function checkInstagramSimulatorStock(
  conversationId: string,
  payload: { store_id: string; product_id: string; quantity: number },
  signal?: AbortSignal
): Promise<SimulatorMessageExchangeResponse> {
  return requestJson<SimulatorMessageExchangeResponse>(
    `/api/v1/simulator/instagram/conversations/${conversationId}/check-stock`,
    {
      method: "POST",
      body: payload,
      signal,
    }
  );
}

export function confirmInstagramSimulatorOrder(
  conversationId: string,
  payload: {
    store_id: string;
    checkout_token: string;
    product_id: string;
    quantity: number;
    delivery_address: string;
    phone?: string | null;
  },
  signal?: AbortSignal
): Promise<SimulatorMessageExchangeResponse> {
  return requestJson<SimulatorMessageExchangeResponse>(
    `/api/v1/simulator/instagram/conversations/${conversationId}/confirm-order`,
    {
      method: "POST",
      body: payload,
      signal,
    }
  );
}
