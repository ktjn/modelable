#nullable enable
using System;
using System.Collections.Generic;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace Modelable.Catalog;

public sealed record CatalogProductReplyV1
{
    [JsonPropertyName("productId")]
    public required Guid ProductId { get; init; }
    [JsonPropertyName("name")]
    public required string Name { get; init; }
}
