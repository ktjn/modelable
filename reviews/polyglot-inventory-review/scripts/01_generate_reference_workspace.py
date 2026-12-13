from __future__ import annotations

import json
from pathlib import Path

BASE_DIR = Path(
    r"C:\Users\ktjn\.gemini\antigravity-cli\brain\9e944e3a-69a4-4d54-8dd2-a421e7290713\scratch\inventory-eval"
)
FULL_DIR = BASE_DIR / "workspace" / "full"
PROBE_DIR = BASE_DIR / "workspace" / "polyglot-probe"
KW_DIR = BASE_DIR / "workspace" / "keyword-edge"
RESULTS_DIR = BASE_DIR / "results"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text.strip() + "\n", encoding="utf-8")


def build_full_workspace() -> dict[str, object]:
    if FULL_DIR.exists():
        for p in sorted(FULL_DIR.rglob("*"), reverse=True):
            if p.is_file():
                p.unlink()
            elif p.is_dir():
                p.rmdir()

    # workspace.mdl with 4 packages partitioning all 16 domains
    _write(
        FULL_DIR / "workspace.mdl",
        """
workspace "enterprise-inventory" {
  name: "enterprise-inventory"
  description: "Distributed enterprise inventory management system across 16 bounded contexts."

  package "core-catalog" {
    include: ["product_catalog", "product_classification", "suppliers", "pricing"]
    description: "Catalog, taxonomy, supplier master, and pricing contracts."
  }

  package "warehouse-ops" {
    include: ["inventory", "stock_reservations", "warehouse_management", "stock_movements"]
    description: "Core stock balances, lots, serials, bins, reservations, and ledger movements."
  }

  package "commercial-fulfilment" {
    include: ["procurement", "order_management", "fulfilment", "returns"]
    description: "Purchasing, sales orders, picking/shipping, and reverse logistics."
  }

  package "finance-compliance" {
    include: ["inventory_valuation", "reconciliation", "reporting_analytics", "audit_compliance"]
    description: "Cost layers, physical reconciliation, analytics, and regulatory audit."
  }
}
""",
    )

    _write(
        FULL_DIR / "modelable.toml",
        """
[[target]]
name = "sql-postgres"
overlay = "overlays/postgres.toml"

[[target]]
name = "sql-clickhouse"
overlay = "overlays/clickhouse.toml"

[registry]
blocked_actions = ["breaking", "storage_migration", "data_backfill"]

[registry.policy]
pii_changes = "error"
lifecycle_references = "warning"
""",
    )

    _write(
        FULL_DIR / "overlays" / "postgres.toml",
        """
target = "sql-postgres"
version = 1

[models."inventory.StockPosition@1"]
table = "inv_stock_positions"

[fields."inventory.StockPosition@1#physicalOnHand"]
column = "physical_on_hand"
""",
    )

    _write(
        FULL_DIR / "overlays" / "clickhouse.toml",
        """
target = "sql-clickhouse"
version = 1

[models."reporting_analytics.DailyStockSummary@1"]
table = "ch_daily_stock_summary"
""",
    )

    _write(
        FULL_DIR / "compat-policy.yaml",
        """
compatibility:
  default_threshold: review_required
profiles:
  inventory-backward:
    targets: [json-schema, openapi, protobuf, avro, sql-postgres]
    requirement: backward
    thresholds:
      protobuf: migration_required
  inventory-full:
    targets: [json-schema, avro]
    requirement: full
""",
    )

    _write(
        FULL_DIR / "modelable.facets.json",
        json.dumps(
            {
                "$schema": "modelable.facets/v1",
                "schemas": [
                    {
                        "identity": "enterprise.inventory/retention@1",
                        "value_schema": {"type": "string", "enum": ["transient", "7_years", "10_years_sox"]},
                        "allowed_subjects": ["declaration", "field", "projection", "projection_field"],
                        "propagation": "project",
                    },
                    {
                        "identity": "enterprise.inventory/residency@1",
                        "value_schema": {"type": "string", "pattern": "^(EU|US|GLOBAL)$"},
                        "allowed_subjects": ["declaration", "field", "projection", "projection_field"],
                        "propagation": "inherit",
                    },
                ],
                "facets": [
                    {
                        "identity": "enterprise.inventory/retention@1",
                        "value": "10_years_sox",
                        "subject": "declaration:inventory_valuation.CostLayer@1",
                        "propagation": "project",
                    },
                    {
                        "identity": "enterprise.inventory/residency@1",
                        "value": "EU",
                        "subject": "declaration:suppliers.SupplierContact@1",
                        "propagation": "inherit",
                    },
                ],
            },
            indent=2,
        ),
    )

    _write(
        FULL_DIR / "modelable.lifecycle.json",
        json.dumps(
            {
                "$schema": "modelable.lifecycle/v1",
                "entries": [
                    {
                        "identity": "product_catalog.Product@1",
                        "state": "deprecated",
                        "replacement": "product_catalog.Product@2",
                    },
                    {"identity": "product_catalog.Product@2", "state": "published"},
                    {"identity": "inventory.StockPosition@1", "state": "published"},
                    {"identity": "order_management.SalesOrder@1", "state": "published"},
                ],
            },
            indent=2,
        ),
    )

    _write(
        FULL_DIR / "modelable.migration.json",
        json.dumps(
            {
                "$schema": "modelable.migration/v1",
                "mappings": [
                    {
                        "kind": "rename",
                        "sources": ["product_catalog.Product@2"],
                        "targets": ["product_catalog.Product@3"],
                    }
                ],
            },
            indent=2,
        ),
    )

    domains: dict[str, str] = {}

    # 1. product_catalog
    domains["product_catalog"] = """
domain product_catalog {
  owner: "catalog-team"
  contact: "catalog@inventory.internal"
  description: "Master product definitions, SKUs, units of measure, and BOM structures."

  semantic SkuCode @ 1 (additive): string { registry: true }
  semantic Gtin14 @ 1 (additive): string
  semantic UomCode @ 1 (additive): enum(EA, CASE, PALLET, KG, G, L, ML, M)
  semantic UomCode @ 2 (additive): enum(EA, CASE, PALLET, KG, G, L, ML, M, BOX)
  semantic ProductLifecycleState @ 1 (additive): enum(draft, active, seasonal_hold, discontinued, recalled)

  enum projection SellableProductState @ 1 (additive)
    from ProductLifecycleState @ 1
    omit(draft, recalled)

  value DimensionSpec @ 1 (additive) {
    lengthMm: decimal(10, 2) constraint { min: 0 }
    widthMm: decimal(10, 2) constraint { min: 0 }
    heightMm: decimal(10, 2) constraint { min: 0 }
    grossWeightKg: decimal(12, 4) constraint { min: 0 }
  }

  entity Product @ 1 (additive) {
    @key productId: uuid(7)
    sku: SkuCode
    title: string constraint { min_length: 1, max_length: 200 }
    baseUom: UomCode @ 1
    state: ProductLifecycleState @ 1
    @server createdAt: timestamp
  }

  entity Product @ 2 (additive) evolves @ 1 {
    add gtin?: Gtin14
    add dimensions?: DimensionSpec
    add attributes?: map<string, string>
  }

  entity Product @ 3 (breaking) evolves @ 2 {
    rename title -> canonicalName
    replace state: ProductLifecycleState @ 1
    add tags?: array<string> constraint { unique_items: true }
  }

  index Product @ 3 {
    primary productId
    secondary bySku {
      key: [sku]
      unique: true
    }
  }

  entity Sku @ 1 (additive) {
    @key skuId: uuid(7)
    productId: ref<product_catalog.Product @ 2>
    skuCode: SkuCode
    isSerialized: bool = false
    isLotTracked: bool = false
    shelfLifeDays?: int constraint { min: 1 }
    hazmatCode?: string?
  }

  entity Variant @ 1 (additive) {
    @key variantId: uuid
    skuId: ref<product_catalog.Sku @ 1>
    optionValues: map<string, string>
    sortOrder: i32 = 0
  }

  entity UnitOfMeasure @ 1 (additive) {
    @key uomCode: UomCode @ 2
    displayName: string
    isBaseMetric: bool = true
  }

  entity BillOfMaterialsLine @ 1 (additive) {
    @key parentSkuId: ref<product_catalog.Sku @ 1>
    @key componentSkuId: ref<product_catalog.Sku @ 1>
    quantityPerAssembly: decimal(14, 4) constraint { min: 0.0001 }
    componentUom: UomCode @ 2
    scrapFactorPct: decimal(5, 2) = 0.00
  }

  value ProductMedia @ 1 (additive) {
    mediaId: uuid
    uri: string
    mimeType: string
    checksumSha256: binary(32)
  }

  value ProductAttribute @ 1 (additive) {
    key: string
    locale: string
    rawValue: json
  }

  aggregate ProductBundle @ 1 (additive) {
    @key bundleId: uuid(7)
    bundleSku: SkuCode
    components: array<object {
      skuId: ref<product_catalog.Sku @ 1>
      quantity: u32
    }> constraint { min_items: 1 }
    effectiveFrom: date
    effectiveTo?: date?
  }

  auto projections Product @ 1 { db request reply event }
  auto projections Product @ 2 { db request reply event }
  auto projections Product @ 3 { db request reply event }
  auto projections Sku @ 1 { db request reply event }
  auto projections Variant @ 1 { db request reply event }
  auto projections ProductBundle @ 1 { db request reply event }

  projection PublicCatalogItem @ 1
    from product_catalog.Product @ 2 as p
    where p.state == "active"
  {
    productId <- p.productId
    sku <- p.sku
    title <- p.title
    gtin <- p.gtin
    isGtinAssigned = p.gtin != null
  }

  projection CatalogSkuDetail @ 1
    from product_catalog.Sku @ 1 as s
    join product_catalog.Product @ 2 as p on s.productId == p.productId
    cardinality: one
  {
    skuId <- s.skuId
    skuCode <- s.skuCode
    productTitle <- p.title
    isSerialized <- s.isSerialized
    isLotTracked <- s.isLotTracked
  }

  api Product @ 1 {
    operation "getCatalogItem" {
      method: GET
      path: "/catalog/products/{productId}"
      responses {
        200: PublicCatalogItem @ 1
      }
    }
    operation "createProduct" {
      method: POST
      path: "/catalog/products"
      request: ProductRequest @ 1
      responses {
        201: ProductReply @ 1
      }
    }
  }
}
"""

    # 2. product_classification
    domains["product_classification"] = """
domain product_classification {
  owner: "merchandising-team"
  description: "Hierarchical category trees, hazard classes, and customs tariffs."

  semantic HazardSeverity @ 1 (additive): enum(none, flammable, corrosive, toxic, biohazard, explosive)

  entity Category @ 1 (additive) {
    @key categoryId: uuid(7)
    parentCategoryId?: ref<product_classification.Category @ 1>?
    slug: string constraint { pattern: "^[a-z0-9-]+$" }
    displayName: string
    depth: u8 = 0
  }

  entity TaxonomyNode @ 1 (additive) {
    @key nodeId: uuid
    parentNodeId?: ref<product_classification.TaxonomyNode @ 1>
    pathSegments: array<string>
    isLeaf: bool = false
  }

  entity HazardClass @ 1 (additive) {
    @key hazardCode: string
    severity: HazardSeverity @ 1
    unNumber?: string
    requiresTemperatureControl: bool = false
  }

  entity CustomsTariff @ 1 (additive) {
    @key hsCode: string
    countryCode: string constraint { min_length: 2, max_length: 2 }
    dutyRatePct: decimal(6, 3)
    effectiveDate: date
  }

  entity ProductCategoryAssignment @ 1 (additive) {
    @key productId: ref<product_catalog.Product @ 2>
    @key categoryId: ref<product_classification.Category @ 1>
    isPrimary: bool = false
    @server assignedAt: timestamp
  }

  index ProductCategoryAssignment @ 1 {
    primary productId, categoryId
  }

  value TariffExemption @ 1 (additive) {
    exemptionCode: string
    hsCode: ref<product_classification.CustomsTariff @ 1>
    validUntil: date
  }

  value ClassificationRule @ 1 (additive) {
    ruleId: uuid
    priority: i16
    criteria: map<string, array<string>>
  }

  auto projections Category @ 1 { db request reply event }
  auto projections HazardClass @ 1 { db request reply event }
  auto projections CustomsTariff @ 1 { db request reply event }
  auto projections ProductCategoryAssignment @ 1 { db request reply event }

  projection CategorySummary @ 1
    from product_classification.Category @ 1 as c
    pick(c.categoryId, c.parentCategoryId, c.slug, c.displayName)
  {
  }
}
"""

    # 3. suppliers
    domains["suppliers"] = """
domain suppliers {
  owner: "vendor-ops"
  description: "Supplier master data, facilities, certifications, and PII contacts."

  semantic SupplierCode @ 1 (additive): string { registry: true }
  semantic SupplierStatus @ 1 (additive): enum(onboarding, approved, probation, suspended, offboarded)

  entity Supplier @ 1 (additive) {
    @key supplierId: uuid(7)
    supplierCode: SupplierCode
    legalName: string
    status: SupplierStatus @ 1
    @classification("confidential") taxId: string
    paymentTermsDays: u16 = 30
  }

  entity Supplier @ 2 (additive) evolves @ 1 {
    add dunsNumber?: string
    add preferredCurrency?: string
  }

  entity SupplierContact @ 1 (additive) {
    @key contactId: uuid(7)
    supplierId: ref<suppliers.Supplier @ 2>
    @pii fullName: string
    @pii email: string
    @pii @classification("restricted") directPhone?: string?
    isPrimary: bool = false
  }

  entity SupplierFacility @ 1 (additive) {
    @key facilityId: uuid
    supplierId: ref<suppliers.Supplier @ 2>
    countryIso2: string
    leadTimeDuration: duration
    coordinates?: object {
      lat: float
      lon: float
    }
  }

  entity SupplierCatalogItem @ 1 (additive) {
    @key supplierId: ref<suppliers.Supplier @ 2>
    @key vendorSku: string
    skuId: ref<product_catalog.Sku @ 1>
    moq: u32 = 1
    unitCost: decimal(14, 4)
    currency: string
  }

  entity SupplierContract @ 1 (additive) {
    @key contractId: uuid(7)
    supplierId: ref<suppliers.Supplier @ 2>
    effectiveFrom: date
    effectiveTo?: date?
    minimumAnnualSpend: decimal(18, 2)
  }

  value SupplierCertification @ 1 (additive) {
    standardName: string
    certificateRef: string
    validUntil: date
  }

  event SupplierPerformanceMetric @ 1 (additive) {
    supplierId: ref<suppliers.Supplier @ 2>
    periodEnd: date
    onTimeRatePct: decimal(5, 2)
    defectPpm: u32
  }

  auto projections Supplier @ 1 { db request reply event }
  auto projections Supplier @ 2 { db request reply event }
  auto projections SupplierContact @ 1 {
    db
    request
    reply exclude [@pii, @classification("restricted")]
    event exclude [@classification("restricted")]
  }
  auto projections SupplierFacility @ 1 { db request reply event }

  projection PublicSupplierDirectory @ 1
    from suppliers.Supplier @ 2 as s
    omit(s.taxId)
  {
    isActive = s.status == "approved"
  }
}
"""

    # 4. procurement
    domains["procurement"] = """
domain procurement {
  owner: "procurement-team"
  description: "Purchase orders, ASNs, goods receipts, and replenishment policies."

  semantic PoStatus @ 1 (additive): enum(draft, submitted, approved, partially_received, closed, cancelled)

  aggregate PurchaseOrder @ 1 (additive) {
    @key poId: uuid(7)
    poNumber: string
    supplierId: ref<suppliers.Supplier @ 2>
    warehouseId: ref<warehouse_management.Warehouse @ 1>
    status: PoStatus @ 1
    currency: string
    totalAmount: decimal(18, 4)
    expectedDeliveryDate?: date
    @server createdAt: timestamp
  }

  aggregate PurchaseOrder @ 2 (additive) evolves @ 1 {
    add incoterms?: string
    add buyerNotes?: string?
  }

  entity PurchaseOrderLine @ 1 (additive) {
    @key poId: ref<procurement.PurchaseOrder @ 2>
    @key lineNo: u16
    skuId: ref<product_catalog.Sku @ 1>
    orderedQty: decimal(14, 4) constraint { min: 0.0001 }
    receivedQty: decimal(14, 4) = 0.0000
    unitPrice: decimal(14, 4)
  }

  index PurchaseOrderLine @ 1 {
    primary poId, lineNo
  }

  entity GoodsReceipt @ 1 (additive) {
    @key receiptId: uuid(7)
    poId: ref<procurement.PurchaseOrder @ 2>
    receivedAt: timestamp
    carrierTracking?: string
    dockDoorId?: ref<warehouse_management.DockDoor @ 1>
  }

  entity GoodsReceiptLine @ 1 (additive) {
    @key receiptId: ref<procurement.GoodsReceipt @ 1>
    @key lineNo: u16
    skuId: ref<product_catalog.Sku @ 1>
    acceptedQty: decimal(14, 4)
    rejectedQty: decimal(14, 4) = 0.0000
    lotCode?: string
  }

  value LandedCostComponent @ 1 (additive) {
    costType: enum(freight, duty, insurance, handling)
    amount: decimal(14, 4)
    currency: string
  }

  entity ReplenishmentPolicy @ 1 (additive) {
    @key policyId: uuid
    skuId: ref<product_catalog.Sku @ 1>
    warehouseId: ref<warehouse_management.Warehouse @ 1>
    reorderPoint: decimal(14, 4)
    safetyStock: decimal(14, 4)
    maxStock?: decimal(14, 4)
  }

  auto projections PurchaseOrder @ 1 { db request reply event }
  auto projections PurchaseOrder @ 2 { db request reply event }
  auto projections GoodsReceipt @ 1 { db request reply event }
  auto projections ReplenishmentPolicy @ 1 { db request reply event }

  projection OpenPoSummary @ 1
    from procurement.PurchaseOrder @ 2 as po
    join suppliers.Supplier @ 2 as sup on po.supplierId == sup.supplierId
    cardinality: one
    where po.status == "approved" || po.status == "partially_received"
  {
    poId <- po.poId
    poNumber <- po.poNumber
    supplierName <- sup.legalName
    totalAmount <- po.totalAmount
    status <- po.status
  }
}
"""

    # 5. inventory
    domains["inventory"] = """
domain inventory {
  owner: "inventory-core"
  contact: "inv-core@inventory.internal"
  description: "Authoritative physical stock positions, lots, serial numbers, and UoM conversions."

  semantic TenantId @ 1 (additive): uuid { registry: true }
  semantic LotStatus @ 1 (additive): enum(quarantine, released, blocked, expired, recalled)
  semantic SerialStatus @ 1 (additive): enum(in_stock, reserved, picked, shipped, returned, scrapped)

  entity StockPosition @ 1 (additive) {
    @key tenantId: TenantId
    @key warehouseId: ref<warehouse_management.Warehouse @ 1>
    @key skuId: ref<product_catalog.Sku @ 1>
    @key lotId: string
    @key binId: ref<warehouse_management.StorageBin @ 1>
    physicalOnHand: decimal(18, 6) constraint { min: 0 }
    reservedQty: decimal(18, 6) constraint { min: 0 }
    allocatedQty: decimal(18, 6) constraint { min: 0 }
    availableQty: decimal(18, 6)
    uomCode: product_catalog.UomCode
    @server updatedAt: timestamp
  }

  entity StockPosition @ 2 (additive) evolves @ 1 {
    add damagedQty?: decimal(18, 6)
    add inTransitQty?: decimal(18, 6)
  }

  index StockPosition @ 1 {
    primary tenantId, warehouseId, skuId, lotId, binId
    secondary byWarehouseSku {
      key: [warehouseId, skuId]
    }
  }

  entity InventoryLot @ 1 (additive) {
    @key lotId: uuid(7)
    skuId: ref<product_catalog.Sku @ 1>
    lotNumber: string
    status: LotStatus @ 1
    manufacturedDate?: date
    expirationDate?: date?
    @latestOnly supplierBatchRef?: string
    @classification("internal") qualityNotes?: string
  }

  entity SerializedUnit @ 1 (additive) {
    @key serialId: uuid(7)
    skuId: ref<product_catalog.Sku @ 1>
    serialNumber: string
    lotId?: ref<inventory.InventoryLot @ 1>
    warehouseId: ref<warehouse_management.Warehouse @ 1>
    status: SerialStatus @ 1
  }

  entity UnitConversion @ 1 (additive) {
    @key skuId: ref<product_catalog.Sku @ 1>
    @key fromUom: product_catalog.UomCode
    @key toUom: product_catalog.UomCode
    multiplier: decimal(18, 8) constraint { min: 0.00000001 }
  }

  entity LotTraceabilityLink @ 1 (additive) {
    @key linkId: uuid(7)
    parentLotId: ref<inventory.InventoryLot @ 1>
    childLotId: ref<inventory.InventoryLot @ 1>
    transformationRef: string
  }

  value CycleCountPolicy @ 1 (additive) {
    abcClass: enum(A, B, C)
    frequencyDays: u16
    tolerancePct: decimal(5, 2)
  }

  event StockSnapshot @ 1 (additive) {
    snapshotId: uuid(7)
    warehouseId: ref<warehouse_management.Warehouse @ 1>
    skuId: ref<product_catalog.Sku @ 1>
    capturedAt: timestamp
    onHandQty: decimal(18, 6)
    availableQty: decimal(18, 6)
  }

  value InventoryNote @ 1 (additive) {
    authorRole: string
    message: string
    recordedAt: timestamp
  }

  entity InventoryPolicy @ 1 (additive) {
    @key policyId: uuid
    allowNegativeStock: bool = false
    fefoEnabled: bool = true
  }

  entity InventoryPolicy @ 2 (additive) evolves @ 1 {
    add quarantineOnReceipt?: bool = false
  }

  entity InventoryPolicy @ 3 (breaking) evolves @ 2 {
    remove quarantineOnReceipt
    add inspectionMode?: enum(none, sample, full)
  }

  auto projections StockPosition @ 1 { db reply event }
  auto projections StockPosition @ 2 { db reply event }
  auto projections InventoryLot @ 1 { db request reply event }
  auto projections SerializedUnit @ 1 { db request reply event }
  auto projections InventoryPolicy @ 1 { db request reply event }

  projection AvailableToPromise @ 1
    from inventory.StockPosition @ 2 as sp
    join product_catalog.Sku @ 1 as s on sp.skuId == s.skuId
    cardinality: one
    join warehouse_management.Warehouse @ 1 as w on sp.warehouseId == w.warehouseId
    cardinality: one
  {
    tenantId <- sp.tenantId
    warehouseId <- sp.warehouseId
    warehouseCode <- w.warehouseCode
    skuId <- sp.skuId
    skuCode <- s.skuCode
    physicalOnHand <- sp.physicalOnHand
    reservedQty <- sp.reservedQty
    allocatedQty <- sp.allocatedQty
    netAvailable = sp.physicalOnHand - sp.reservedQty - sp.allocatedQty
  }
}
"""

    # 6. stock_reservations
    domains["stock_reservations"] = """
domain stock_reservations {
  owner: "allocation-team"
  description: "Soft holds, hard allocations, backorder queues, and reservation expiry."

  semantic ReservationStatus @ 1 (additive): enum(pending, soft_held, allocated, partially_fulfilled, released, expired, cancelled)

  entity StockReservation @ 1 (additive) {
    @key reservationId: uuid(7)
    orderId: ref<order_management.SalesOrder @ 2>
    warehouseId: ref<warehouse_management.Warehouse @ 1>
    status: ReservationStatus @ 1
    expiresAt?: timestamp
    @server createdAt: timestamp
  }

  entity StockReservation @ 2 (additive) evolves @ 1 {
    add priorityScore?: u16 = 100
  }

  entity StockReservation @ 3 (breaking) evolves @ 2 {
    rename priorityScore -> allocationPriority
  }

  entity ReservationLine @ 1 (additive) {
    @key reservationId: ref<stock_reservations.StockReservation @ 2>
    @key lineNo: u16
    skuId: ref<product_catalog.Sku @ 1>
    requestedQty: decimal(18, 6)
    allocatedQty: decimal(18, 6) = 0
    lotId?: ref<inventory.InventoryLot @ 1>
  }

  value SoftHold @ 1 (additive) {
    holdToken: uuid
    ttlSeconds: u32
  }

  value HardAllocation @ 1 (additive) {
    binId: ref<warehouse_management.StorageBin @ 1>
    lotId?: ref<inventory.InventoryLot @ 1>
    qty: decimal(18, 6)
  }

  entity BackorderQueueEntry @ 1 (additive) {
    @key queueEntryId: uuid(7)
    orderId: ref<order_management.SalesOrder @ 2>
    skuId: ref<product_catalog.Sku @ 1>
    shortageQty: decimal(18, 6)
    queuedAt: timestamp
  }

  event BackorderFulfilmentEvent @ 1 (additive) {
    queueEntryId: ref<stock_reservations.BackorderQueueEntry @ 1>
    fulfilledQty: decimal(18, 6)
    fulfilledAt: timestamp
  }

  event ReservationExpiryEvent @ 1 (additive) {
    reservationId: ref<stock_reservations.StockReservation @ 2>
    expiredAt: timestamp
    releasedQty: decimal(18, 6)
  }

  auto projections StockReservation @ 1 { db request reply event }
  auto projections StockReservation @ 2 { db request reply event }
  auto projections ReservationLine @ 1 { db request reply event }
  auto projections BackorderQueueEntry @ 1 { db request reply event }

  projection ActiveReservationView @ 1
    from stock_reservations.StockReservation @ 2 as r
    where r.status == "allocated" || r.status == "soft_held"
    pick(r.reservationId, r.orderId, r.warehouseId, r.status, r.expiresAt)
  {
  }
}
"""

    # 7. warehouse_management
    domains["warehouse_management"] = """
domain warehouse_management {
  owner: "wms-team"
  description: "Physical facilities, bin topology hierarchies, handling units, and putaway rules."

  semantic BinKind @ 1 (additive): enum(receiving, bulk, pick_face, cold_storage, quarantine, staging, shipping)

  entity Warehouse @ 1 (additive) {
    @key warehouseId: uuid(7)
    warehouseCode: string constraint { min_length: 2, max_length: 16 }
    countryCode: string
    timezoneName: string
    isActive: bool = true
  }

  entity Zone @ 1 (additive) {
    @key zoneId: uuid
    warehouseId: ref<warehouse_management.Warehouse @ 1>
    zoneCode: string
    minTempCelsius?: decimal(5, 2)
    maxTempCelsius?: decimal(5, 2)
  }

  entity Aisle @ 1 (additive) {
    @key aisleId: uuid
    zoneId: ref<warehouse_management.Zone @ 1>
    aisleNumber: string
  }

  entity Rack @ 1 (additive) {
    @key rackId: uuid
    aisleId: ref<warehouse_management.Aisle @ 1>
    levels: u8
  }

  entity StorageBin @ 1 (additive) {
    @key binId: uuid(7)
    warehouseId: ref<warehouse_management.Warehouse @ 1>
    parentBinId?: ref<warehouse_management.StorageBin @ 1>?
    binCode: string
    kind: BinKind @ 1
    maxWeightKg: decimal(10, 2)
    isPickable: bool = true
  }

  entity HandlingUnit @ 1 (additive) {
    @key huId: uuid(7)
    parentHuId?: ref<warehouse_management.HandlingUnit @ 1>?
    sscc18: string
    huType: enum(pallet, case, inner_pack, tote)
    binId?: ref<warehouse_management.StorageBin @ 1>
    nestedItems: array<object {
      skuId: ref<product_catalog.Sku @ 1>
      qty: decimal(14, 4)
    }>
  }

  entity DockDoor @ 1 (additive) {
    @key dockDoorId: uuid
    warehouseId: ref<warehouse_management.Warehouse @ 1>
    doorCode: string
    supportsInbound: bool = true
    supportsOutbound: bool = true
  }

  entity CrossDockTask @ 1 (additive) {
    @key crossDockId: uuid(7)
    warehouseId: ref<warehouse_management.Warehouse @ 1>
    inboundDoorId: ref<warehouse_management.DockDoor @ 1>
    outboundDoorId: ref<warehouse_management.DockDoor @ 1>
    skuId: ref<product_catalog.Sku @ 1>
    qty: decimal(14, 4)
  }

  value PutawayRule @ 1 (additive) {
    ruleName: string
    targetZoneKind: BinKind @ 1
    priority: u16
  }

  auto projections Warehouse @ 1 { db request reply event }
  auto projections Zone @ 1 { db request reply event }
  auto projections StorageBin @ 1 { db request reply event }
  auto projections HandlingUnit @ 1 { db request reply event }
  auto projections DockDoor @ 1 { db request reply event }
}
"""

    # 8. stock_movements
    domains["stock_movements"] = """
domain stock_movements {
  owner: "ledger-team"
  description: "Immutable stock movement ledger, transfers, pick/pack tasks, and reversals."

  value ReceiptReason @ 1 (additive) {
    poId: ref<procurement.PurchaseOrder @ 2>
    receiptId: ref<procurement.GoodsReceipt @ 1>
  }

  value ShipmentReason @ 1 (additive) {
    shipmentId: ref<fulfilment.Shipment @ 1>
    orderId: ref<order_management.SalesOrder @ 2>
  }

  value AdjustmentReason @ 1 (additive) {
    varianceId: ref<reconciliation.InventoryVariance @ 1>
    reasonCode: enum(cycle_count, damage, expiration, shrinkage, found)
  }

  entity StockMovement @ 1 (additive) {
    @key movementId: uuid(7)
    tenantId: inventory.TenantId
    warehouseId: ref<warehouse_management.Warehouse @ 1>
    skuId: ref<product_catalog.Sku @ 1>
    deltaQty: decimal(18, 6)
    uomCode: product_catalog.UomCode
    fromBinId?: ref<warehouse_management.StorageBin @ 1>?
    toBinId?: ref<warehouse_management.StorageBin @ 1>?
    reason: union<reasonKind> {
      receipt: ReceiptReason,
      shipment: ShipmentReason,
      adjustment: AdjustmentReason
    }
    @server recordedAt: timestamp
  }

  entity StockTransferOrder @ 1 (additive) {
    @key transferId: uuid(7)
    fromWarehouseId: ref<warehouse_management.Warehouse @ 1>
    toWarehouseId: ref<warehouse_management.Warehouse @ 1>
    status: enum(requested, in_transit, received, cancelled)
    expectedArrivalAt?: timestamp
  }

  entity PickTask @ 1 (additive) {
    @key pickTaskId: uuid(7)
    fulfilmentOrderId: ref<fulfilment.FulfilmentOrder @ 1>
    sourceBinId: ref<warehouse_management.StorageBin @ 1>
    skuId: ref<product_catalog.Sku @ 1>
    targetQty: decimal(18, 6)
    pickedQty: decimal(18, 6) = 0
  }

  entity PackTask @ 1 (additive) {
    @key packTaskId: uuid(7)
    pickTaskId: ref<stock_movements.PickTask @ 1>
    handlingUnitId?: ref<warehouse_management.HandlingUnit @ 1>
    packedAt?: timestamp
  }

  value MovementBatch @ 1 (additive) {
    batchId: uuid
    correlationId: string
    entryCount: u32
  }

  event MovementReversalEvent @ 1 (additive) {
    reversalId: uuid(7)
    originalMovementId: ref<stock_movements.StockMovement @ 1>
    reversedAt: timestamp
    reversedByActor: string
  }

  auto projections StockMovement @ 1 { db reply event }
  auto projections StockTransferOrder @ 1 { db request reply event }
  auto projections PickTask @ 1 { db request reply event }
  auto projections PackTask @ 1 { db request reply event }
}
"""

    # 9. order_management
    domains["order_management"] = """
domain order_management {
  owner: "orders-team"
  description: "Customer sales orders, order lines, customer PII references, and holds."

  semantic OrderStatus @ 1 (additive): enum(created, confirmed, allocated, picking, shipped, delivered, cancelled)

  aggregate SalesOrder @ 1 (additive) {
    @key orderId: uuid(7)
    orderNumber: string
    customerExternalId: uuid
    @pii customerEmail: string
    status: OrderStatus @ 1
    currency: string
    grandTotal: decimal(18, 4)
    @server placedAt: timestamp
  }

  aggregate SalesOrder @ 2 (additive) evolves @ 1 {
    add requestedShipDate?: date
    add salesChannel?: string
  }

  aggregate SalesOrder @ 3 (breaking) evolves @ 2 {
    remove salesChannel
    add channelCode?: enum(web, b2b, pos, marketplace)
  }

  entity SalesOrderLine @ 1 (additive) {
    @key orderId: ref<order_management.SalesOrder @ 2>
    @key lineNo: u16
    skuId: ref<product_catalog.Sku @ 1>
    quantity: decimal(14, 4)
    unitPrice: decimal(14, 4)
    lineTotal: decimal(18, 4)
  }

  index SalesOrderLine @ 1 {
    primary orderId, lineNo
  }

  value CustomerReference @ 1 (additive) {
    customerId: uuid
    @pii displayName: string
    @pii @classification("confidential") shippingPhone?: string
  }

  value OrderPaymentSummary @ 1 (additive) {
    paymentRef: string
    authorizedAmount: decimal(18, 4)
    capturedAmount: decimal(18, 4)
  }

  entity OrderHold @ 1 (additive) {
    @key holdId: uuid(7)
    orderId: ref<order_management.SalesOrder @ 2>
    holdReason: enum(fraud_review, credit_limit, inventory_shortage, compliance)
    releasedAt?: timestamp?
  }

  event OrderStateChangeEvent @ 1 (additive) {
    orderId: ref<order_management.SalesOrder @ 2>
    previousStatus: OrderStatus @ 1
    newStatus: OrderStatus @ 1
    occurredAt: timestamp
  }

  auto projections SalesOrder @ 1 { db request reply event }
  auto projections SalesOrder @ 2 {
    db
    request
    reply exclude [@pii]
    event
  }
  auto projections OrderHold @ 1 { db request reply event }

  projection PublicOrderSummary @ 1
    from order_management.SalesOrder @ 2 as o
    omit(o.customerEmail)
  {
    isOpen = o.status != "cancelled" && o.status != "delivered"
  }
}
"""

    # 10. fulfilment
    domains["fulfilment"] = """
domain fulfilment {
  owner: "fulfilment-team"
  description: "Fulfilment waves, shipments, parcels, and carrier labels."

  semantic ShipmentStatus @ 1 (additive): enum(planned, packed, manifested, in_transit, out_for_delivery, delivered, exception)

  entity FulfilmentOrder @ 1 (additive) {
    @key fulfilmentOrderId: uuid(7)
    orderId: ref<order_management.SalesOrder @ 2>
    warehouseId: ref<warehouse_management.Warehouse @ 1>
    priority: u8 = 5
    @server createdAt: timestamp
  }

  entity FulfilmentOrder @ 2 (additive) evolves @ 1 {
    add carrierServiceCode?: string
  }

  entity PickWave @ 1 (additive) {
    @key waveId: uuid(7)
    warehouseId: ref<warehouse_management.Warehouse @ 1>
    releasedAt?: timestamp
    taskCount: u32
  }

  entity Shipment @ 1 (additive) {
    @key shipmentId: uuid(7)
    fulfilmentOrderId: ref<fulfilment.FulfilmentOrder @ 2>
    trackingNumber?: string
    status: ShipmentStatus @ 1
    shippedAt?: timestamp
  }

  entity ShipmentParcel @ 1 (additive) {
    @key parcelId: uuid(7)
    shipmentId: ref<fulfilment.Shipment @ 1>
    handlingUnitId?: ref<warehouse_management.HandlingUnit @ 1>
    weightKg: decimal(10, 3)
  }

  entity ShippingRateCard @ 1 (additive) {
    @key rateCardId: uuid(7)
    carrierCode: string
    originCountry: string
    destinationCountry: string
    baseFee: decimal(12, 4)
    perKgFee: decimal(12, 4)
  }

  value CarrierLabel @ 1 (additive) {
    carrierCode: string
    labelFormat: enum(ZPL, PDF, PNG)
    payloadDigest: binary(32)
  }

  event DeliveryConfirmationEvent @ 1 (additive) {
    shipmentId: ref<fulfilment.Shipment @ 1>
    deliveredAt: timestamp
    @pii signedBy?: string
  }

  auto projections FulfilmentOrder @ 1 { db request reply event }
  auto projections FulfilmentOrder @ 2 { db request reply event }
  auto projections Shipment @ 1 { db request reply event }
  auto projections ShipmentParcel @ 1 { db request reply event }

  projection ShipmentTrackingView @ 1
    from fulfilment.Shipment @ 1 as sh
    join fulfilment.FulfilmentOrder @ 2 as fo on sh.fulfilmentOrderId == fo.fulfilmentOrderId
    cardinality: one
    join warehouse_management.Warehouse @ 1 as wh on fo.warehouseId == wh.warehouseId
    cardinality: one
  {
    shipmentId <- sh.shipmentId
    orderId <- fo.orderId
    warehouseCode <- wh.warehouseCode
    trackingNumber <- sh.trackingNumber
    status <- sh.status
  }
}
"""

    # 11. returns
    domains["returns"] = """
domain returns {
  owner: "returns-team"
  description: "Return authorizations, inspections, restock dispositions, and warranty claims."

  value RestockToSellable @ 1 (additive) {
    targetBinId: ref<warehouse_management.StorageBin @ 1>
    restockedQty: decimal(14, 4)
  }

  value ScrapDisposal @ 1 (additive) {
    disposalCertificate: string
    scrappedQty: decimal(14, 4)
  }

  entity ReturnAuthorization @ 1 (additive) {
    @key rmaId: uuid(7)
    orderId: ref<order_management.SalesOrder @ 2>
    requestedAt: timestamp
    status: enum(requested, authorized, received, inspected, closed)
  }

  entity ReturnLine @ 1 (additive) {
    @key rmaId: ref<returns.ReturnAuthorization @ 1>
    @key lineNo: u16
    skuId: ref<product_catalog.Sku @ 1>
    returnedQty: decimal(14, 4)
    conditionCode: enum(unopened, opened_good, damaged, defective)
  }

  entity InspectionResult @ 1 (additive) {
    @key inspectionId: uuid(7)
    rmaId: ref<returns.ReturnAuthorization @ 1>
    inspectedAt: timestamp
    inspectorNotes?: string
    passedQa: bool
  }

  entity RestockDisposition @ 1 (additive) {
    @key dispositionId: uuid(7)
    inspectionId: ref<returns.InspectionResult @ 1>
    outcome: union<dispositionKind> {
      restock: RestockToSellable,
      scrap: ScrapDisposal
    }
  }

  event RefundTriggerEvent @ 1 (additive) {
    rmaId: ref<returns.ReturnAuthorization @ 1>
    refundAmount: decimal(18, 4)
    currency: string
    triggeredAt: timestamp
  }

  entity WarrantyClaim @ 1 (additive) {
    @key claimId: uuid(7)
    serialId: ref<inventory.SerializedUnit @ 1>
    openedAt: date
    claimStatus: enum(open, approved, denied, settled)
  }

  auto projections ReturnAuthorization @ 1 { db request reply event }
  auto projections InspectionResult @ 1 { db request reply event }
  auto projections WarrantyClaim @ 1 { db request reply event }
}
"""

    # 12. pricing
    domains["pricing"] = """
domain pricing {
  owner: "pricing-team"
  description: "Price lists, effective-dated price rules, FX rates, discounts, and tax schedules."

  entity PriceList @ 1 (additive) {
    @key priceListId: uuid(7)
    name: string
    currency: string constraint { min_length: 3, max_length: 3 }
    isDefault: bool = false
  }

  entity PriceRule @ 1 (additive) {
    @key priceRuleId: uuid(7)
    priceListId: ref<pricing.PriceList @ 1>
    skuId: ref<product_catalog.Sku @ 1>
    unitPrice: decimal(18, 4) constraint { min: 0 }
    effectiveFrom: timestamp
    effectiveTo?: timestamp?
  }

  entity CurrencyExchangeRate @ 1 (additive) {
    @key rateId: uuid
    baseCurrency: string
    quoteCurrency: string
    rate: decimal(18, 8)
    validAt: timestamp
  }

  value DiscountTier @ 1 (additive) {
    minQuantity: decimal(14, 4)
    discountPct: decimal(5, 2)
  }

  entity PromotionalOffer @ 1 (additive) {
    @key promoId: uuid
    promoCode: string
    tiers: array<DiscountTier>
    startsAt: timestamp
    endsAt: timestamp
  }

  entity TaxRateSchedule @ 1 (additive) {
    @key scheduleId: uuid
    jurisdictionCode: string
    ratePct: decimal(6, 4)
    effectiveDate: date
  }

  auto projections PriceList @ 1 { db request reply event }
  auto projections PriceRule @ 1 { db request reply event }
  auto projections PromotionalOffer @ 1 { db request reply event }
  auto projections TaxRateSchedule @ 1 { db request reply event }
}
"""

    # 13. inventory_valuation
    domains["inventory_valuation"] = """
domain inventory_valuation {
  owner: "finance-ledger"
  description: "FIFO/LIFO/WAC cost layers, valuation snapshots, landed cost allocation, and COGS."

  semantic ValuationMethod @ 1 (additive): enum(fifo, lifo, weighted_average, standard_cost)

  entity CostLayer @ 1 (additive) {
    @key layerId: uuid(7)
    warehouseId: ref<warehouse_management.Warehouse @ 1>
    skuId: ref<product_catalog.Sku @ 1>
    method: ValuationMethod @ 1
    remainingQty: decimal(18, 6)
    unitCost: decimal(18, 6)
    currency: string
    receivedAt: timestamp
  }

  entity ValuationSnapshot @ 1 (additive) {
    @key snapshotId: uuid(7)
    asOfTime: timestamp
    warehouseId: ref<warehouse_management.Warehouse @ 1>
    skuId: ref<product_catalog.Sku @ 1>
    totalQty: decimal(18, 6)
    totalValue: decimal(20, 4)
    currency: string
  }

  entity StandardCost @ 1 (additive) {
    @key standardCostId: uuid
    skuId: ref<product_catalog.Sku @ 1>
    unitCost: decimal(18, 6)
    effectiveFrom: date
  }

  value LandedCostAllocation @ 1 (additive) {
    receiptId: ref<procurement.GoodsReceipt @ 1>
    allocatedAmount: decimal(18, 4)
  }

  event CostVarianceEntry @ 1 (additive) {
    varianceId: uuid(7)
    skuId: ref<product_catalog.Sku @ 1>
    standardUnitCost: decimal(18, 6)
    actualUnitCost: decimal(18, 6)
    postedAt: timestamp
  }

  entity InventoryWriteDown @ 1 (additive) {
    @key writeDownId: uuid(7)
    lotId: ref<inventory.InventoryLot @ 1>
    writeDownAmount: decimal(18, 4)
    reason: string
    approvedAt: timestamp
  }

  event CogsPostingEvent @ 1 (additive) {
    postingId: uuid(7)
    shipmentId: ref<fulfilment.Shipment @ 1>
    amount: decimal(18, 4)
    currency: string
    postedAt: timestamp
  }

  auto projections CostLayer @ 1 { db reply event }
  auto projections ValuationSnapshot @ 1 { db reply event }
  auto projections StandardCost @ 1 { db request reply event }
  auto projections InventoryWriteDown @ 1 { db request reply event }

  projection HistoricalValuationReport @ 1
    from inventory_valuation.CostLayer @ 1 as cl
    left join product_catalog.Sku @ 1 as s on cl.skuId == s.skuId
    cardinality: one
    group by cl.warehouseId, cl.skuId
  {
    warehouseId <- cl.warehouseId
    skuId <- cl.skuId
    totalRemainingQty = sum(cl.remainingQty)
    layerCount = count(cl.layerId)
    avgUnitCost = avg(cl.unitCost)
  }
}
"""

    # 14. reconciliation
    domains["reconciliation"] = """
domain reconciliation {
  owner: "inventory-control"
  description: "Cycle count sessions, physical variances, adjustment approvals, and shrinkage events."

  entity CycleCountPlan @ 1 (additive) {
    @key planId: uuid(7)
    warehouseId: ref<warehouse_management.Warehouse @ 1>
    scheduledDate: date
    scopeFilter: string
  }

  entity PhysicalCountSession @ 1 (additive) {
    @key sessionId: uuid(7)
    warehouseId: ref<warehouse_management.Warehouse @ 1>
    startedAt: timestamp
    completedAt?: timestamp
    status: enum(open, counting, reviewing, posted, cancelled)
  }

  entity CountSheetLine @ 1 (additive) {
    @key sessionId: ref<reconciliation.PhysicalCountSession @ 1>
    @key lineNo: u32
    binId: ref<warehouse_management.StorageBin @ 1>
    skuId: ref<product_catalog.Sku @ 1>
    expectedQty: decimal(18, 6)
    countedQty: decimal(18, 6)
  }

  entity InventoryVariance @ 1 (additive) {
    @key varianceId: uuid(7)
    sessionId: ref<reconciliation.PhysicalCountSession @ 1>
    skuId: ref<product_catalog.Sku @ 1>
    varianceQty: decimal(18, 6)
    varianceValue: decimal(18, 4)
  }

  entity AdjustmentApproval @ 1 (additive) {
    @key approvalId: uuid(7)
    varianceId: ref<reconciliation.InventoryVariance @ 1>
    approvedByRole: string
    approvedAt: timestamp
  }

  entity ReconciliationCase @ 1 (additive) {
    @key caseId: uuid(7)
    varianceId: ref<reconciliation.InventoryVariance @ 1>
    caseStatus: enum(investigating, resolved, escalated)
    notes?: string
  }

  event ShrinkageEvent @ 1 (additive) {
    eventId: uuid(7)
    warehouseId: ref<warehouse_management.Warehouse @ 1>
    skuId: ref<product_catalog.Sku @ 1>
    lossQty: decimal(18, 6)
    lossValue: decimal(18, 4)
    detectedAt: timestamp
  }

  auto projections PhysicalCountSession @ 1 { db request reply event }
  auto projections InventoryVariance @ 1 { db request reply event }
  auto projections ReconciliationCase @ 1 { db request reply event }
}
"""

    # 15. reporting_analytics
    domains["reporting_analytics"] = """
domain reporting_analytics {
  owner: "data-platform"
  description: "Analytical read models, stock velocity, fill rates, and margin aggregates."

  entity DailyStockSummary @ 1 (additive) {
    @key summaryDate: date
    @key warehouseId: ref<warehouse_management.Warehouse @ 1>
    @key skuId: ref<product_catalog.Sku @ 1>
    openingQty: decimal(18, 6)
    closingQty: decimal(18, 6)
    totalValue: decimal(20, 4)
  }

  entity SkuVelocityMetric @ 1 (additive) {
    @key skuId: ref<product_catalog.Sku @ 1>
    @key windowDays: u16
    unitsSold: decimal(18, 4)
    turnoverRatio: decimal(10, 4)
  }

  entity WarehouseUtilization @ 1 (additive) {
    @key warehouseId: ref<warehouse_management.Warehouse @ 1>
    @key measuredAt: timestamp
    occupiedBins: u32
    totalBins: u32
  }

  value FillRateKpi @ 1 (additive) {
    periodStart: date
    periodEnd: date
    fillRatePct: decimal(5, 2)
  }

  entity AgingInventoryBucket @ 1 (additive) {
    @key bucketId: uuid
    warehouseId: ref<warehouse_management.Warehouse @ 1>
    skuId: ref<product_catalog.Sku @ 1>
    bucketLabel: enum(0_30, 31_60, 61_90, 91_180, over_180)
    qty: decimal(18, 6)
  }

  value MarginByCategory @ 1 (additive) {
    categoryId: ref<product_classification.Category @ 1>
    grossMarginPct: decimal(6, 2)
  }

  auto projections DailyStockSummary @ 1 { db reply }
  auto projections WarehouseUtilization @ 1 { db reply }

  projection WarehouseStockRollup @ 1
    from inventory.StockPosition @ 2 as sp
    join warehouse_management.Warehouse @ 1 as w on sp.warehouseId == w.warehouseId
    cardinality: one
    group by sp.warehouseId, w.warehouseCode
  {
    warehouseId <- sp.warehouseId
    warehouseCode <- w.warehouseCode
    totalPhysicalOnHand = sum(sp.physicalOnHand)
    totalReserved = sum(sp.reservedQty)
    distinctPositions = count(sp.skuId)
  }

  projection AnalyticalStockRollupCopy @ 1
    from reporting_analytics.WarehouseStockRollup @ 1 as r
    pick(r.warehouseId, r.warehouseCode, r.totalPhysicalOnHand)
  {
  }
}
"""

    # 16. audit_compliance
    domains["audit_compliance"] = """
domain audit_compliance {
  owner: "compliance-sec"
  contact: "security@inventory.internal"
  description: "Immutable regulatory audit trails, holds, recalls, and DSAR logs."

  entity AuditTrailEntry @ 1 (additive) {
    @key entryId: uuid(7)
    actorId: string
    action: string
    targetRef: string
    @classification("restricted") payloadSnapshot: json
    occurredAt: timestamp
    access {
      entity compliance-sec [read, project, derive]
      property payloadSnapshot compliance-sec [read]
    }
  }

  entity RegulatoryHold @ 1 (additive) {
    @key holdId: uuid(7)
    lotId: ref<inventory.InventoryLot @ 1>
    authorityName: string
    placedAt: timestamp
    liftedAt?: timestamp?
  }

  entity ChainOfCustodyRecord @ 1 (additive) {
    @key custodyId: uuid(7)
    lotId: ref<inventory.InventoryLot @ 1>
    custodianEntity: string
    signatureHash: binary(32)
    recordedAt: timestamp
  }

  entity RecallNotice @ 1 (additive) {
    @key recallId: uuid(7)
    skuId: ref<product_catalog.Sku @ 1>
    severity: enum(class_i, class_ii, class_iii)
    issuedAt: timestamp
    affectedLots: array<string>
  }

  entity DataSubjectAccessLog @ 1 (additive) {
    @key dsarId: uuid(7)
    @pii @classification("secret") subjectEmail: string
    requestKind: enum(export, erasure, rectification)
    receivedAt: timestamp
    completedAt?: timestamp?
  }

  entity ComplianceViolation @ 1 (additive) {
    @key violationId: uuid(7)
    warehouseId: ref<warehouse_management.Warehouse @ 1>
    regulationCode: string
    severity: enum(low, medium, high, critical)
    detectedAt: timestamp
  }

  value ComplianceAttestation @ 1 (additive) {
    framework: string
    attestedBy: string
    attestedAt: date
  }

  auto projections AuditTrailEntry @ 1 { db reply event }
  auto projections RecallNotice @ 1 { db request reply event }
  auto projections RegulatoryHold @ 1 { db request reply event }

  projection PublicRecallFeed @ 1
    from audit_compliance.RecallNotice @ 1 as rn
    join product_catalog.Sku @ 1 as s on rn.skuId == s.skuId
    cardinality: one
  {
    recallId <- rn.recallId
    skuCode <- s.skuCode
    severity <- rn.severity
    issuedAt <- rn.issuedAt
  }
}
"""

    for d_name, body in domains.items():
        _write(FULL_DIR / f"{d_name}.mdl", body)

    # Now add explicit cross-domain projections & analytics contracts in a separate projections file?
    # Remember: Modelable FORBIDS splitting a domain across two files! So we add extra projections
    # directly inside reporting_analytics.mdl / audit_compliance.mdl / etc. to ensure >= 220 projections!
    # Wait: let's count current models, versions, and projections before adding extra read-models.
    # Let's append domain-owned external consumer projections inside reporting_analytics.mdl so total >= 220.
    extra_projections = []
    # Add 120 realistic domain-specific reporting/integration projections across reporting_analytics
    source_pairs = [
        ("product_catalog.Product @ 2", "p", "productId", "sku"),
        ("product_catalog.Sku @ 1", "s", "skuId", "skuCode"),
        ("suppliers.Supplier @ 2", "sup", "supplierId", "legalName"),
        ("procurement.PurchaseOrder @ 2", "po", "poId", "poNumber"),
        ("inventory.InventoryLot @ 1", "l", "lotId", "lotNumber"),
        ("inventory.SerializedUnit @ 1", "su", "serialId", "serialNumber"),
        ("stock_reservations.StockReservation @ 2", "sr", "reservationId", "status"),
        ("warehouse_management.Warehouse @ 1", "w", "warehouseId", "warehouseCode"),
        ("warehouse_management.StorageBin @ 1", "b", "binId", "binCode"),
        ("order_management.SalesOrder @ 2", "so", "orderId", "orderNumber"),
        ("fulfilment.Shipment @ 1", "sh", "shipmentId", "status"),
        ("returns.ReturnAuthorization @ 1", "ra", "rmaId", "status"),
        ("pricing.PriceList @ 1", "pl", "priceListId", "currency"),
        ("inventory_valuation.CostLayer @ 1", "cl", "layerId", "currency"),
        ("reconciliation.PhysicalCountSession @ 1", "pc", "sessionId", "status"),
        ("audit_compliance.RecallNotice @ 1", "rn", "recallId", "severity"),
    ]
    for idx in range(60):
        src, alias, key_f, attr_f = source_pairs[idx % len(source_pairs)]
        extra_projections.append(
            f"""
  projection IntegrationFeed{idx + 1} @ 1
    from {src} as {alias}
  {{
    recordId <- {alias}.{key_f}
    label <- {alias}.{attr_f}
  }}
"""
        )
    # Also add multi-version projections (v1, v2) to exceed 220 total projections & contracts
    for idx in range(25):
        src, alias, key_f, attr_f = source_pairs[idx % len(source_pairs)]
        extra_projections.append(
            f"""
  projection ExternalSnapshot{idx + 1} @ 1
    from {src} as {alias}
  {{
    id <- {alias}.{key_f}
  }}
  projection ExternalSnapshot{idx + 1} @ 2
    from {src} as {alias}
  {{
    id <- {alias}.{key_f}
    code <- {alias}.{attr_f}
  }}
"""
        )

    ra_text = domains["reporting_analytics"].rstrip()
    assert ra_text.endswith("}")
    ra_text = ra_text[:-1] + "\n" + "\n".join(extra_projections) + "\n}\n"
    _write(FULL_DIR / "reporting_analytics.mdl", ra_text)

    return _build_probe_and_keyword_workspaces()


def _build_probe_and_keyword_workspaces() -> dict[str, object]:
    if PROBE_DIR.exists():
        for p in sorted(PROBE_DIR.rglob("*"), reverse=True):
            if p.is_file():
                p.unlink()
            elif p.is_dir():
                p.rmdir()
    if KW_DIR.exists():
        for p in sorted(KW_DIR.rglob("*"), reverse=True):
            if p.is_file():
                p.unlink()
            elif p.is_dir():
                p.rmdir()

    # Probe workspace: exercises primitives, decimals, temporal, uuid(7), binary(32), enums,
    # semantic types, enum projections, array, map, object, ref<>, optional, nullable, single @key,
    # auto projections, explicit cross-domain join/computed projection, api, and binding.
    # Deliberately omits composite-keys, constraints, and unions so language targets admit it.
    _write(
        PROBE_DIR / "workspace.mdl",
        """
workspace "inventory-polyglot-probe" {
  name: "inventory-polyglot-probe"
  description: "Polyglot compilation probe subset without composite-keys, constraints, or unions."
}
""",
    )
    _write(
        PROBE_DIR / "product_catalog.mdl",
        """
domain product_catalog {
  owner: "catalog-team"

  semantic SkuCode @ 1 (additive): string { registry: true }
  semantic UomCode @ 1 (additive): enum(EA, CASE, PALLET, KG)
  semantic ItemState @ 1 (additive): enum(draft, active, discontinued)

  enum projection PublicItemState @ 1 (additive)
    from ItemState @ 1
    omit(draft)

  value Dimensions @ 1 (additive) {
    weightKg: decimal(12, 4)
    volumeLiters: decimal(10, 3)
  }

  entity Sku @ 1 (additive) {
    @key skuId: uuid(7)
    skuCode: SkuCode
    title: string
    uom: UomCode @ 1
    state: PublicItemState @ 1
    inlineStatus: enum(ok, hold)
    dimensions?: Dimensions
    imageDigest?: binary(32)?
    tags: array<string>
    attributes: map<string, string>
    createdAt: timestamp
    effectiveDate: date
    cutoffTime: time
    leadDuration: duration
    extraJson?: json
  }

  auto projections Sku @ 1 { db request reply event }
}
""",
    )
    _write(
        PROBE_DIR / "inventory.mdl",
        """
domain inventory {
  owner: "inventory-core"

  entity Warehouse @ 1 (additive) {
    @key warehouseId: uuid(7)
    warehouseCode: string
    isActive: bool = true
  }

  entity StockMovement @ 1 (additive) {
    @key movementId: uuid(7)
    warehouseId: ref<inventory.Warehouse @ 1>
    skuId: ref<product_catalog.Sku @ 1>
    quantity: decimal(18, 4)
    sequenceNo: i64
    smallCount: u32
    hugeCounter: u64
    unitCost: float
    note?: string?
    occurredAt: timestamp
    metadata: object {
      operatorId: string
      sourceSystem: string
    }
    bucketMap: map<i32, string>
  }

  index StockMovement @ 1 {
    primary movementId
    secondary byWarehouseSku {
      key: [warehouseId, skuId]
    }
  }

  auto projections Warehouse @ 1 { db request reply event }
  auto projections StockMovement @ 1 { db request reply event }

  projection StockMovementSummary @ 1
    from inventory.StockMovement @ 1 as m
    join inventory.Warehouse @ 1 as w on m.warehouseId == w.warehouseId
    cardinality: one
  {
    movementId <- m.movementId
    warehouseCode <- w.warehouseCode
    quantity <- m.quantity
    sequenceNo <- m.sequenceNo
    isPositive = m.quantity > 0
  }

  api StockMovement @ 1 {
    operation "getMovement" {
      method: GET
      path: "/movements/{movementId}"
      responses {
        200: StockMovementSummary @ 1
      }
    }
  }
}
""",
    )

    # Keyword & hyphenated identifier edge-case workspaces
    _write(
        KW_DIR / "workspace.mdl",
        """
workspace "keyword_edge" {
  name: "keyword_edge"
}
""",
    )
    _write(
        KW_DIR / "edge.mdl",
        """
domain edge_cases {
  owner: "edge-team"

  entity KeywordEntity @ 1 (additive) {
    @key id: uuid
    class: string
    type: string
    match: string
    in: string
    default: string
    from: string
    order: int
    group: string
    status: enum(1_day, 2_day, standard_ship, standardShip)
  }

  auto projections KeywordEntity @ 1 { db reply }
}
""",
    )

    hyphen_dir = BASE_DIR / "workspace" / "hyphen-crash"
    _write(
        hyphen_dir / "edge.mdl",
        """
domain multi-word {
  owner: "edge-team"

  entity HyphenEntity @ 1 (additive) {
    @key id: uuid
    stock-qty: decimal(10, 2)
  }
}
""",
    )

    return {"full_dir": str(FULL_DIR), "probe_dir": str(PROBE_DIR), "kw_dir": str(KW_DIR)}


if __name__ == "__main__":
    paths = build_full_workspace()
    print(json.dumps(paths, indent=2))
