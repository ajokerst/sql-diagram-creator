CREATE OR ALTER PROCEDURE sales.OrdersReport @From date, @Region int = NULL
AS
BEGIN
    SET NOCOUNT ON;
    DECLARE @rows int;

    IF @Region IS NULL
        SELECT @Region = MIN(r.Id) FROM dbo.Region r;

    WITH totals AS (
        SELECT o.CustomerId, SUM(l.Quantity * l.Price) AS Total, COUNT(*) AS Lines
        FROM sales.Orders o WITH (NOLOCK)
        INNER JOIN sales.OrderLines l ON l.OrderId = o.Id
        WHERE o.OrderDate >= @From AND o.Status IN ('open', 'and closed')
        GROUP BY o.CustomerId
        HAVING SUM(l.Quantity * l.Price) > 100
    )
    SELECT TOP (50) c.Name AS 'Customer name', r.Name AS Region, t.Total,
           CASE WHEN t.Total > 1000 THEN 'large' ELSE 'small' END AS Size
    FROM dbo.Customers c
    JOIN totals t ON t.CustomerId = c.Id
    LEFT OUTER JOIN dbo.Region r ON r.Id = c.RegionId AND r.Active = 1
    OUTER APPLY (SELECT TOP 1 v.VisitedAt FROM crm.Visits v WHERE v.CustomerId = c.Id ORDER BY v.VisitedAt DESC) last
    WHERE c.RegionId = @Region
       OR EXISTS (SELECT 1 FROM crm.Favorites f WHERE f.CustomerId = c.Id)
    ORDER BY t.Total DESC, c.Name;

    INSERT INTO audit.ReportRuns (RunAt, Customers)
    SELECT SYSDATETIME(), COUNT(*) FROM dbo.Customers;
END
GO
