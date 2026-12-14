/**
 * @modelable domain: customer
 * @modelable name: CustomerDb
 * @modelable owner: customer-team
 * @modelable kind: projection
 * @modelable version: 1
 * @modelable source: customer.Customer@1
 */
import type { CatalogProductReplyV1 } from "./catalog.ProductReply.v1";

export interface CustomerCustomerDbV1 {
  customerId: string;
  displayName: string;
  email: string;
  internalRiskNotes?: string;
  status: 'active' | 'suspended' | 'deleted';
  tags: string[];
  metadata: Record<string, number>;
  address?: { line1: string; line2?: string };
  favoriteProduct?: CatalogProductReplyV1;
  createdAt: string;
  updatedAt?: string;
}
export type CustomerDb = CustomerCustomerDbV1;
