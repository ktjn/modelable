#nullable enable
using System;
using System.Collections.Generic;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace Modelable.Customer;

public sealed record CustomerCustomerReplyV1
{
    [JsonPropertyName("customerId")]
    public required Guid CustomerId { get; init; }
    [JsonPropertyName("displayName")]
    public required string DisplayName { get; init; }
    [JsonPropertyName("status")]
    public required string Status { get; init; }
    [JsonPropertyName("tags")]
    public required List<string> Tags { get; init; }
    [JsonPropertyName("metadata")]
    public required Dictionary<string, int> Metadata { get; init; }
    [JsonPropertyName("address")]
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    public CustomerCustomerReplyV1Address? Address { get; init; }
    [JsonPropertyName("favoriteProduct")]
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    public string? FavoriteProduct { get; init; }
    [JsonPropertyName("createdAt")]
    public required DateTime CreatedAt { get; init; }
    [JsonPropertyName("updatedAt")]
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    public DateTime? UpdatedAt { get; init; }
}

public sealed record CustomerCustomerReplyV1Address
{
    [JsonPropertyName("line1")]
    public required string Line1 { get; init; }
    [JsonPropertyName("line2")]
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    public string? Line2 { get; init; }
}
