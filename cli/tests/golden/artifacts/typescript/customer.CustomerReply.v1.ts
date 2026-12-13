/**
 * @modelable domain: customer
 * @modelable name: CustomerReply
 * @modelable owner: customer-team
 * @modelable kind: projection
 * @modelable version: 1
 * @modelable source: customer.Customer@1
 */
import type { CatalogProductReplyV1 } from "./catalog.ProductReply.v1";

export interface CustomerCustomerReplyV1 {
  customerId: string;
  displayName: string;
  status: 'active' | 'suspended' | 'deleted';
  tags: string[];
  metadata: Record<string, number>;
  address?: { line1: string; line2?: string };
  favoriteProduct?: CatalogProductReplyV1;
  createdAt: string;
  updatedAt?: string;
}
export type CustomerReply = CustomerCustomerReplyV1;
