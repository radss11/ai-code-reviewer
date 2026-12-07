function IssueCard({ issue }) {
  // new reviews: line is an integer and code is filled in by the server
  // old reviews: line is a code snippet string
  const code = issue.code || (typeof issue.line === "string" ? issue.line : "");
  const lineNo = typeof issue.line === "number" ? issue.line : null;

  return (
    <div style={{ background: "#fef9c3", borderRadius: 6, padding: 10, marginTop: 8 }}>
      <span style={{ fontSize: 12, fontWeight: "bold", color: "#92400e" }}>
        [{issue.severity}]
      </span>
      {lineNo !== null && (
        <span style={{ fontSize: 12, marginLeft: 8, color: "#92400e" }}>line {lineNo}</span>
      )}
      {code && (
        <code
          style={{
            display: "block",
            fontSize: 12,
            margin: "6px 0",
            padding: "6px 8px",
            background: "#1f2937",
            color: "#f9fafb",
            borderRadius: 4,
            fontFamily: "monospace",
            textAlign: "left",
            whiteSpace: "pre-wrap",
            wordBreak: "break-word",
          }}
        >
          {code}
        </code>
      )}
      <p style={{ fontSize: 13, margin: 0, color: "#374151" }}>{issue.comment}</p>
    </div>
  );
}

function FileCard({ review }) {
  const verdictColor = {
    approved: "#16a34a",
    needs_changes: "#d97706",
    critical: "#dc2626",
  };

  return (
    <div style={{ border: "1px solid #e5e7eb", borderRadius: 8, padding: 16, marginBottom: 16 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
        <h3 style={{ margin: 0, fontSize: 14, fontFamily: "monospace" }}>{review.filename}</h3>
        <span style={{ color: verdictColor[review.verdict], fontWeight: "bold", fontSize: 13 }}>
          {review.verdict}
        </span>
      </div>
      <p style={{ color: "#6b7280", fontSize: 13, margin: "8px 0" }}>{review.summary}</p>
      {review.issues?.length > 0 && (
        <div>
          {review.issues.map((issue, i) => (
            <IssueCard key={i} issue={issue} />
          ))}
        </div>
      )}
    </div>
  );
}

function ReviewFeed({ reviews }) {
  if (reviews.length === 0) return null;
  return (
    <div>
      <h2>Review Results</h2>
      {reviews.map((r, i) => (
        <FileCard key={i} review={r} />
      ))}
    </div>
  );
}

export default ReviewFeed;