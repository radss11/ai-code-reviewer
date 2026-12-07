import { useState } from "react";
import PRInput from "./components/PRInput";
import ReviewFeed from "./components/ReviewFeed";
import useWebSocket from "./hooks/useWebSocket";

const API_URL = "http://localhost:8000";
const API_KEY = "randomly_generated_api_key";

function App() {
  const [prId, setPrId] = useState(null);
  const [reviews, setReviews] = useState([]);
  const [done, setDone] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useWebSocket(prId, (message) => {
    if (message.status === "waiting_quota") {
      const when = message.resume_at ? new Date(message.resume_at).toLocaleString() : "later";
      setNotice(`Gemini daily quota reached. The review will resume at ${when}.`);
      return;
    }
    if (message.done) {
      setNotice("");
      if (message.error) setError(`Review failed: ${message.error}`);
      setDone(true);
      setLoading(false);
      return;
    }
    setNotice("");
    setReviews((prev) => [...prev, message]);
  });

  const handleSubmit = async (url) => {
    setPrId(null); // forces a fresh WebSocket even when the same PR is submitted again
    setReviews([]);
    setDone(false);
    setError("");
    setNotice("");
    setLoading(true);

    try {
      const res = await fetch(`${API_URL}/review`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "x-api-key": API_KEY,
        },
        body: JSON.stringify({ pr_url: url }),
      });
      const data = await res.json();

      if (data.error || data.detail) {
        setError(data.error || String(data.detail));
        setLoading(false);
        return;
      }

      setPrId(data.pr_id);
    } catch (e) {
      setError("Could not reach the backend. Is Docker running?");
      setLoading(false);
    }
  };

  const handleDownload = async () => {
    try {
      const res = await fetch(`${API_URL}/export/${prId}`, {
        headers: { "x-api-key": API_KEY },
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const blob = await res.blob();
      const link = document.createElement("a");
      link.href = URL.createObjectURL(blob);
      link.download = `review-${prId}.md`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(link.href);
    } catch (e) {
      setError("Could not download the report.");
    }
  };

  return (
    <div style={{ maxWidth: 800, margin: "40px auto", fontFamily: "sans-serif", padding: "0 20px" }}>
      <h1>🔍 AI Code Review</h1>
      <PRInput onSubmit={handleSubmit} loading={loading} />
      {error && (
        <div style={{
          background: "#fef2f2", border: "1px solid #fca5a5",
          borderRadius: 8, padding: "12px 16px", marginBottom: 16, color: "#dc2626"
        }}>
          ⚠️ {error}
        </div>
      )}
      {notice && (
        <div style={{
          background: "#fffbeb", border: "1px solid #fcd34d",
          borderRadius: 8, padding: "12px 16px", marginBottom: 16, color: "#b45309"
        }}>
          ⏳ {notice}
        </div>
      )}
      {loading && !notice && (
        <div style={{ color: "#6b7280", marginBottom: 16 }}>
          ⏳ Fetching diff and running AI review...
        </div>
      )}
      {done && !error && (
        <div style={{
          background: "#f0fdf4", border: "1px solid #86efac",
          borderRadius: 8, padding: "12px 16px", marginBottom: 16, color: "#16a34a",
          display: "flex", justifyContent: "space-between", alignItems: "center"
        }}>
          <span>
            ✅ Review complete! {reviews.length} file{reviews.length !== 1 ? "s" : ""} reviewed.
          </span>
          {reviews.length > 0 && (
            <button
              onClick={handleDownload}
              style={{
                background: "#16a34a", color: "#fff", border: "none",
                borderRadius: 6, padding: "6px 12px", cursor: "pointer", fontSize: 13
              }}
            >
              Download report (.md)
            </button>
          )}
        </div>
      )}
      <ReviewFeed reviews={reviews} />
    </div>
  );
}

export default App;