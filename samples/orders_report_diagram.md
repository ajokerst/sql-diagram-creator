# orders_report.sql

## 1. Query

```mermaid
flowchart LR
  t1["dbo.Region AS r"]
```

| SELECT |
|---|
| `@Region = MIN(r.Id)` |

## 2. CTE totals

```mermaid
flowchart LR
  t1["sales.Orders AS o"]
  t2["sales.OrderLines AS l"]
  t1 ---|"INNER JOIN<br/>l.OrderId = o.Id"| t2
```

| SELECT | Name |
|---|---|
| `o.CustomerId` |  |
| `SUM(l.Quantity * l.Price)` | `Total` |
| `COUNT(*)` | `Lines` |

| JOIN | Table | Condition |
|---|---|---|
| INNER JOIN | `sales.OrderLines AS l` | `l.OrderId = o.Id` |

| WHERE |
|---|
| `o.OrderDate >= @From` |
| `AND o.Status IN ('open', 'and closed')` |

| GROUP BY |
|---|
| `o.CustomerId` |

| HAVING |
|---|
| `SUM(l.Quantity * l.Price) > 100` |

## 3. Query

```mermaid
flowchart LR
  t1["dbo.Customers AS c"]
  t2(["totals (CTE) AS t"])
  t3["dbo.Region AS r"]
  t4(["subquery AS last"])
  t1 ---|"INNER JOIN<br/>t.CustomerId = c.Id"| t2
  t1 ---|"LEFT JOIN<br/>r.Id = c.RegionId AND r.Active = 1"| t3
  t1 ---|"OUTER APPLY"| t4
```

| SELECT | Name |
|---|---|
| `c.Name` | `Customer name` |
| `r.Name` | `Region` |
| `t.Total` |  |
| `CASE WHEN t.Total > 1000 THEN 'large' ELSE 'small' END` | `Size` |

| JOIN | Table | Condition |
|---|---|---|
| INNER JOIN | `totals (CTE) AS t` | `t.CustomerId = c.Id` |
| LEFT JOIN | `dbo.Region AS r` | `r.Id = c.RegionId AND r.Active = 1` |
| OUTER APPLY | `subquery AS last` |  |

| WHERE |
|---|
| `c.RegionId = @Region` |
| `OR EXISTS(SELECT 1 FROM crm.Favorites AS f WHERE f.CustomerId = c.Id)` |

| ORDER BY | Direction |
|---|---|
| `t.Total` | DESC |
| `c.Name` | ASC |

| Rows |
|---|
| `TOP 50` |

## 4. Subquery last

```mermaid
flowchart LR
  t1["crm.Visits AS v"]
```

| SELECT |
|---|
| `v.VisitedAt` |

| WHERE |
|---|
| `v.CustomerId = c.Id` |

| ORDER BY | Direction |
|---|---|
| `v.VisitedAt` | DESC |

| Rows |
|---|
| `TOP 1` |

## 5. Subquery in WHERE

```mermaid
flowchart LR
  t1["crm.Favorites AS f"]
```

| SELECT |
|---|
| `1` |

| WHERE |
|---|
| `f.CustomerId = c.Id` |

## 6. INSERT INTO audit.ReportRuns

```mermaid
flowchart LR
  t1["dbo.Customers"]
```

| SELECT |
|---|
| `SYSDATETIME()` |
| `COUNT(*)` |
