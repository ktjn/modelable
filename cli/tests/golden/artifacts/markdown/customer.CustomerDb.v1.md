# CustomerDb v1

**Domain:** customer  
**Name:** CustomerDb  
**Version:** 1  
**Artifact ID:** customer.CustomerDb.v1  
**Artifact:** customer.CustomerDb.v1.md  
**Owner:** customer-team  
**Kind:** projection  
**Auto generated:** yes  
**Source:** customer.Customer @ 1 as customer  

## Sources

| Model | Version | Alias |
|---|---|---|
| customer.Customer | 1 | customer |

## Fields

| Field | Type | Lineage | Annotations | Classification |
|---|---|---|---|---|
| customerId | uuid | direct: customer.customerId (customer.Customer) | — | — |
| displayName | string | direct: customer.displayName (customer.Customer) | — | — |
| email | string | direct: customer.email (customer.Customer) | @pii | — |
| internalRiskNotes | string | direct: customer.internalRiskNotes (customer.Customer) | — | secret |
| status | enum(active, suspended, deleted) | direct: customer.status (customer.Customer) | — | — |
| tags | array<string> | direct: customer.tags (customer.Customer) | — | — |
| metadata | map<string,int> | direct: customer.metadata (customer.Customer) | — | — |
| address | object | direct: customer.address (customer.Customer) | — | — |
| favoriteProduct | ref<catalog.ProductReply> | direct: customer.favoriteProduct (customer.Customer) | — | — |
| createdAt | timestamp | direct: customer.createdAt (customer.Customer) | @server | — |
| updatedAt | timestamp | direct: customer.updatedAt (customer.Customer) | @server | — |
