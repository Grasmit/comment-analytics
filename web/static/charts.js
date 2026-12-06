// Sentiment per campaign as a stacked horizontal bar chart.
// The page puts the rows in <script id="sentiment-data" type="application/json">.

const SENTIMENT_COLORS = { positive: "#198754", neutral: "#adb5bd", negative: "#dc3545" };

function drawSentimentChart() {
  const canvas = document.getElementById("sentiment-chart");
  const source = document.getElementById("sentiment-data");
  if (!canvas || !source) return;

  const rows = JSON.parse(source.textContent);
  const datasets = Object.entries(SENTIMENT_COLORS).map(([sentiment, color]) => ({
    label: sentiment[0].toUpperCase() + sentiment.slice(1),
    data: rows.map((row) => row[sentiment]),
    backgroundColor: color,
  }));

  new Chart(canvas, {
    type: "bar",
    data: { labels: rows.map((row) => `${row.campaign_id} ${row.campaign_name}`), datasets },
    options: {
      indexAxis: "y",
      scales: {
        x: { stacked: true, title: { display: true, text: "Comments" } },
        y: { stacked: true },
      },
    },
  });
}

drawSentimentChart();
