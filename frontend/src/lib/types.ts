export type StockStatus = "out_of_stock" | "low_stock" | "in_stock";

export type OrderStatus =
  | "pending"
  | "confirmed"
  | "paid"
  | "fulfilled"
  | "cancelled"
  | "refunded";

export interface HealthResponse {
  status: string;
  service: string;
  version: string;
  timestamp: string;
}

export interface DbHealthResponse {
  status: string;
  database: string;
  check: number;
  timestamp: string;
}

export interface DemoStoreInfo {
  store_id: string;
  name: string;
  slug: string;
  default_currency: string;
  timezone: string;
}

export interface Product {
  id: string;
  store_id: string;
  name: string;
  description: string | null;
  sku: string;
  category: string | null;
  price: string | number;
  currency: string;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface ProductCreate {
  store_id: string;
  name: string;
  description?: string | null;
  sku: string;
  category?: string | null;
  price: string | number;
  currency: string;
  is_active: boolean;
}

export interface ProductUpdate {
  name?: string;
  description?: string | null;
  sku?: string;
  category?: string | null;
  price?: string | number;
  currency?: string;
  is_active?: boolean;
}

export interface PaginatedResponse<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export type ProductListResponse = PaginatedResponse<Product>;

export interface InventoryItem {
  id: string;
  store_id: string;
  product_id: string;
  available_quantity: number;
  low_stock_threshold: number;
  is_low_stock: boolean;
  stock_status: StockStatus;
  created_at: string;
  updated_at: string;
}

export interface InventoryCreate {
  store_id: string;
  product_id: string;
  available_quantity: number;
  low_stock_threshold: number;
}

export interface InventoryUpdate {
  available_quantity?: number;
  quantity_delta?: number;
  low_stock_threshold?: number;
}

export type InventoryListResponse = PaginatedResponse<InventoryItem>;

export interface OrderItem {
  id: string;
  store_id: string;
  order_id: string;
  product_id: string | null;
  product_name: string;
  sku: string;
  unit_price: string | number;
  quantity: number;
  line_total: string | number;
  created_at: string;
  updated_at: string;
}

export interface Order {
  id: string;
  store_id: string;
  customer_id: string;
  channel_id: string | null;
  conversation_id: string | null;
  order_number: string;
  status: OrderStatus;
  total_amount: string | number;
  currency: string;
  notes: string | null;
  placed_at: string;
  created_at: string;
  updated_at: string;
  items: OrderItem[];
}

export interface OrderUpdate {
  status?: OrderStatus;
  notes?: string | null;
}

export type OrderListResponse = PaginatedResponse<Order>;

export interface Customer {
  id: string;
  store_id: string;
  name: string | null;
  phone: string | null;
  email: string | null;
  whatsapp_id: string | null;
  instagram_id: string | null;
  metadata_json: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface CustomerCreate {
  store_id: string;
  name?: string | null;
  phone?: string | null;
  email?: string | null;
  whatsapp_id?: string | null;
  instagram_id?: string | null;
  metadata_json?: Record<string, unknown>;
}

export interface CustomerUpdate {
  name?: string | null;
  phone?: string | null;
  email?: string | null;
  whatsapp_id?: string | null;
  instagram_id?: string | null;
  metadata_json?: Record<string, unknown>;
}

export type CustomerListResponse = PaginatedResponse<Customer>;

export interface StorefrontCheckoutItemRequest {
  product_id: string;
  quantity: number;
}

export interface StorefrontCheckoutRequest {
  checkout_token: string;
  name: string;
  phone: string;
  email?: string | null;
  delivery_address: string;
  items: StorefrontCheckoutItemRequest[];
}

export interface StorefrontCheckoutItemResponse {
  product_id: string | null;
  product_name: string;
  sku: string;
  unit_price: string | number;
  quantity: number;
  line_total: string | number;
}

export interface StorefrontCheckoutResponse {
  order_id: string;
  order_number: string;
  status: OrderStatus;
  total_amount: string | number;
  currency: string;
  placed_at: string;
  items: StorefrontCheckoutItemResponse[];
}

export type AssistantRole = "buyer" | "seller";

export interface AssistantHistoryMessage {
  role: "user" | "assistant";
  content: string;
}

export interface SellerAssistantChatRequest {
  store_id: string;
  message: string;
  history: AssistantHistoryMessage[];
}

export interface SellerAssistantToolTrace {
  call_id: string;
  tool_name: string;
  status: "executed" | "rejected";
  error_type: string | null;
}

export interface SellerAssistantChatResponse {
  role: AssistantRole;
  store_id: string;
  provider: string;
  model: string;
  assistant_mode?: "llm" | "tool_fallback";
  fallback_reason?: string | null;
  message: string;
  iterations: number;
  tool_calls: SellerAssistantToolTrace[];
}

export interface SimulatorCustomerSummary {
  id: string;
  name: string | null;
  phone: string | null;
  whatsapp_id: string | null;
  instagram_id: string | null;
}

export interface SimulatorProductCard {
  product_id: string;
  name: string;
  description: string | null;
  sku: string;
  category: string | null;
  price: string | number;
  currency: string;
  available_quantity: number | null;
  stock_status: "in_stock" | "low_stock" | "out_of_stock" | "untracked";
}

export interface SimulatorMessagePayload {
  demo_mode?: boolean;
  assistant_mode?: "llm" | "tool_fallback" | "provider_unavailable";
  action?: "welcome" | "select_product" | "stock_check" | "confirm_order" | "order_confirmed";
  products?: SimulatorProductCard[];
  product_id?: string;
  product_name?: string;
  sku?: string;
  unit_price?: string | number;
  currency?: string;
  quantity?: number;
  available_quantity?: number | null;
  stock_status?: "in_stock" | "low_stock" | "out_of_stock" | "untracked";
  is_active?: boolean;
  can_order?: boolean;
  delivery_address?: string;
  order?: StorefrontCheckoutResponse;
}

export interface SimulatorMessage {
  id: string;
  conversation_id: string;
  direction: "inbound" | "outbound";
  sender_type: "customer" | "ai" | "agent" | "system";
  message_type: string;
  body: string | null;
  payload_json: SimulatorMessagePayload;
  sent_at: string;
}

export interface SimulatorConversationSummary {
  id: string;
  store_id: string;
  channel_id: string;
  customer: SimulatorCustomerSummary;
  status: string;
  last_message_at: string | null;
  last_message_preview: string | null;
  created_at: string;
}

export interface SimulatorConversationListResponse {
  store_id: string;
  channel_id: string;
  demo_mode: boolean;
  conversations: SimulatorConversationSummary[];
}

export interface SimulatorConversationDetailResponse {
  conversation: SimulatorConversationSummary;
  messages: SimulatorMessage[];
}

export interface SimulatorMessageExchangeResponse {
  conversation: SimulatorConversationSummary;
  appended_messages: SimulatorMessage[];
  order?: StorefrontCheckoutResponse | null;
  created_new_order?: boolean | null;
}

export const ALLOWED_ORDER_STATUS_TRANSITIONS: Record<OrderStatus, OrderStatus[]> = {
  pending: ["confirmed", "paid", "cancelled"],
  confirmed: ["paid", "fulfilled", "cancelled"],
  paid: ["fulfilled", "cancelled", "refunded"],
  fulfilled: ["refunded"],
  cancelled: [],
  refunded: [],
};

export const CANCELLABLE_ORDER_STATUSES: ReadonlySet<OrderStatus> = new Set([
  "pending",
  "confirmed",
  "paid",
]);

export const REALIZED_REVENUE_STATUSES: ReadonlySet<OrderStatus> = new Set([
  "confirmed",
  "paid",
  "fulfilled",
]);
