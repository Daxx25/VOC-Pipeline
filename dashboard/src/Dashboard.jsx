import React, { useEffect, useState, useMemo } from 'react';
import {
  XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer, BarChart, Bar,
} from 'recharts';

// ----------------------------------------------------------------------------
// Design tokens — editorial / professional-services aesthetic.
// Ivory + ink + oxblood + sage, paired serif display with clean sans body.
// Avoids the generic SaaS-purple-on-white pattern.
// ----------------------------------------------------------------------------

const COLORS = {
  bg: '#F4EFE6',
  bgAlt: '#EAE2D2',
  ink: '#1A1612',
  inkMuted: '#5C5247',
  oxblood: '#7A1F2B',
  sage: '#506B5A',
  brass: '#A88B3D',
  paper: '#FBF8F1',
};

const AREA_COLORS = {
  'Work Capture': '#7A1F2B',
  'AI Narratives': '#A88B3D',
  'Activity Clustering': '#506B5A',
  'PMS Integration': '#3D5A6B',
  'Work Intelligence & Analytics': '#6B3D5A',
  'Admin & Configuration': '#8C6F47',
  'Privacy & Security': '#5A3D3D',
  'Onboarding & Support': '#3D6B5A',
  'Mobile': '#2D2D2D',
};

const SENTIMENT_COLOR = {
  positive: '#506B5A',
  neutral: '#8C7F6E',
  mixed: '#A88B3D',
  negative: '#7A1F2B',
};

const fonts = {
  display: '"Cormorant Garamond", Georgia, serif',
  body: '"Inter Tight", -apple-system, BlinkMacSystemFont, sans-serif',
  mono: '"IBM Plex Mono", "SFMono-Regular", Menlo, monospace',
};

// ----------------------------------------------------------------------------
// Reusable primitives
// ----------------------------------------------------------------------------

const Pill = ({ children, color, bg, border }) => (
  <span style={{
    display: 'inline-block', padding: '2px 8px', borderRadius: 2,
    fontFamily: fonts.mono, fontSize: 10, letterSpacing: '0.08em',
    textTransform: 'uppercase', color: color || COLORS.ink,
    background: bg || 'transparent', border: border || `1px solid ${COLORS.ink}`,
  }}>{children}</span>
);

const StatusPill = ({ status }) => {
  const map = {
    emerging: { color: '#fff', bg: COLORS.brass, label: 'Emerging' },
    established: { color: '#fff', bg: COLORS.ink, label: 'Established' },
    stable: { color: COLORS.ink, bg: 'transparent', label: 'Stable' },
    fading: { color: COLORS.inkMuted, bg: 'transparent', label: 'Fading' },
  };
  const m = map[status] || map.stable;
  return <Pill color={m.color} bg={m.bg} border={`1px solid ${COLORS.ink}`}>{m.label}</Pill>;
};

const SeverityPill = ({ severity }) => {
  const map = {
    critical: { color: '#fff', bg: COLORS.oxblood },
    high: { color: COLORS.oxblood, bg: 'transparent', border: `1px solid ${COLORS.oxblood}` },
    medium: { color: COLORS.ink, bg: 'transparent' },
    low: { color: COLORS.inkMuted, bg: 'transparent' },
  };
  const m = map[severity] || map.medium;
  return <Pill color={m.color} bg={m.bg} border={m.border || `1px solid ${COLORS.ink}33`}>{severity}</Pill>;
};

const SectionHeader = ({ overline, title, count }) => (
  <div style={{ marginBottom: 20 }}>
    <div style={{
      fontFamily: fonts.mono, fontSize: 10, letterSpacing: '0.2em',
      textTransform: 'uppercase', color: COLORS.inkMuted, marginBottom: 4,
    }}>{overline}</div>
    <div style={{ display: 'flex', alignItems: 'baseline', gap: 14,
      borderBottom: `1px solid ${COLORS.ink}`, paddingBottom: 6 }}>
      <h2 style={{
        fontFamily: fonts.display, fontWeight: 500, fontSize: 28,
        letterSpacing: '-0.01em', margin: 0, color: COLORS.ink,
      }}>{title}</h2>
      {count != null && <span style={{ fontFamily: fonts.mono, fontSize: 11, color: COLORS.inkMuted }}>{count}</span>}
    </div>
  </div>
);

const NumberKpi = ({ label, value, accent, sublabel }) => (
  <div style={{ flex: 1, padding: '0 24px', borderRight: `1px solid ${COLORS.ink}33` }}>
    <div style={{
      fontFamily: fonts.mono, fontSize: 10, letterSpacing: '0.15em',
      textTransform: 'uppercase', color: COLORS.inkMuted, marginBottom: 6,
    }}>{label}</div>
    <div style={{
      fontFamily: fonts.display, fontSize: 56, lineHeight: 1, fontWeight: 500,
      letterSpacing: '-0.02em', color: accent || COLORS.ink,
    }}>{value}</div>
    {sublabel && <div style={{ fontFamily: fonts.body, fontSize: 11, color: COLORS.inkMuted, marginTop: 4 }}>{sublabel}</div>}
  </div>
);

const SentimentBar = ({ sentiments, total }) => {
  const order = ['positive', 'neutral', 'mixed', 'negative'];
  return (
    <div style={{ display: 'flex', height: 8, width: '100%', border: `1px solid ${COLORS.ink}33` }}>
      {order.map((s) => {
        const count = sentiments[s] || 0;
        const pct = (count / Math.max(total, 1)) * 100;
        if (!pct) return null;
        return <div key={s} title={`${s}: ${count}`} style={{ width: `${pct}%`, background: SENTIMENT_COLOR[s] }} />;
      })}
    </div>
  );
};

const Quote = ({ text, attribution }) => (
  <div style={{
    fontFamily: fonts.display, fontStyle: 'italic', fontSize: 16, lineHeight: 1.5,
    color: COLORS.ink, borderLeft: `2px solid ${COLORS.oxblood}`,
    paddingLeft: 14, margin: '8px 0',
  }}>
    “{text}”
    {attribution && (
      <div style={{
        fontFamily: fonts.mono, fontStyle: 'normal', fontSize: 10,
        letterSpacing: '0.08em', textTransform: 'uppercase',
        color: COLORS.inkMuted, marginTop: 6,
      }}>— {attribution}</div>
    )}
  </div>
);

// ----------------------------------------------------------------------------
// Tabs
// ----------------------------------------------------------------------------

const TABS = [
  { id: 'overview', label: 'Overview' },
  { id: 'trends', label: 'Trends' },
  { id: 'pain', label: 'Pain Points' },
  { id: 'requests', label: 'Feature Requests' },
  { id: 'conversations', label: 'Conversations' },
];

// ----------------------------------------------------------------------------
// Overview tab
// ----------------------------------------------------------------------------

const Overview = ({ data, onJumpTo }) => {
  const emergingCount = data.trends.filter((t) => t.status === 'emerging').length;
  const negativeAreas = data.product_area_breakdown
    .map((a) => ({ ...a, neg: a.sentiments.negative || 0 }))
    .sort((a, b) => b.neg - a.neg);
  const topEmerging = data.trends.find((t) => t.status === 'emerging');

  return (
    <div>
      <div style={{
        display: 'flex', padding: '32px 0',
        borderTop: `1px solid ${COLORS.ink}`, borderBottom: `1px solid ${COLORS.ink}`,
        marginBottom: 40,
      }}>
        <NumberKpi label="Conversations" value={data.totals.conversations} />
        <NumberKpi label="Themes Extracted" value={data.totals.themes} />
        <NumberKpi label="Pain Points" value={data.totals.pain_points} />
        <NumberKpi label="Feature Requests" value={data.totals.feature_requests} />
        <NumberKpi label="Emerging Trends" value={emergingCount} accent={COLORS.brass} />
        <NumberKpi label="Review Queue" value={data.totals.review_queue} sublabel="flagged extractions" />
      </div>

      <div style={{ display: 'grid', gridTemplateColumns: '1.6fr 1fr', gap: 48, marginBottom: 48 }}>
        <div>
          <SectionHeader overline="Time Series" title="Theme volume by product area" />
          <div style={{ height: 280, marginTop: 16 }}>
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={data.timeline} margin={{ top: 5, right: 10, left: -20, bottom: 5 }}>
                <CartesianGrid stroke={`${COLORS.ink}1A`} vertical={false} />
                <XAxis dataKey="date" tick={{ fontFamily: fonts.mono, fontSize: 9, fill: COLORS.inkMuted }}
                  tickFormatter={(d) => d.slice(5)} interval={1} />
                <YAxis tick={{ fontFamily: fonts.mono, fontSize: 9, fill: COLORS.inkMuted }} />
                <Tooltip contentStyle={{ background: COLORS.paper, border: `1px solid ${COLORS.ink}`, fontFamily: fonts.body, fontSize: 12 }} />
                {Object.keys(AREA_COLORS).map((area) => (
                  <Bar key={area} dataKey={area} stackId="a" fill={AREA_COLORS[area]} />
                ))}
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
        <div>
          <SectionHeader overline="By Surface Area" title="Sentiment composition" />
          <div style={{ marginTop: 16 }}>
            {negativeAreas.map((a) => (
              <div key={a.product_area} style={{ marginBottom: 14 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', marginBottom: 5 }}>
                  <span style={{ fontFamily: fonts.body, fontSize: 13, color: COLORS.ink, fontWeight: 500 }}>{a.product_area}</span>
                  <span style={{ fontFamily: fonts.mono, fontSize: 11, color: COLORS.inkMuted }}>{a.theme_count} themes</span>
                </div>
                <SentimentBar sentiments={a.sentiments} total={a.theme_count} />
              </div>
            ))}
            <div style={{ display: 'flex', gap: 12, marginTop: 14,
              fontFamily: fonts.mono, fontSize: 9, letterSpacing: '0.08em',
              textTransform: 'uppercase', color: COLORS.inkMuted }}>
              {['positive', 'neutral', 'mixed', 'negative'].map((s) => (
                <span key={s} style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                  <span style={{ width: 8, height: 8, background: SENTIMENT_COLOR[s], display: 'inline-block' }} />{s}
                </span>
              ))}
            </div>
          </div>
        </div>
      </div>

      {topEmerging && (
        <>
          <SectionHeader overline="Headline This Week" title="Top emerging signal" />
          <div style={{ background: COLORS.paper, padding: 32, border: `1px solid ${COLORS.ink}`, marginBottom: 32 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', marginBottom: 16 }}>
              <div>
                <Pill border={`1px solid ${COLORS.ink}`}>{topEmerging.product_area}</Pill>
                <h3 style={{ fontFamily: fonts.display, fontSize: 30, fontWeight: 500, letterSpacing: '-0.01em', margin: '12px 0 4px', color: COLORS.ink }}>
                  {topEmerging.label}
                </h3>
                <div style={{ fontFamily: fonts.body, fontSize: 13, color: COLORS.inkMuted }}>
                  {topEmerging.recent_account_count} accounts mentioned this in the last two weeks · {topEmerging.prior_mentions} prior.
                </div>
              </div>
              <StatusPill status={topEmerging.status} />
            </div>
            {topEmerging.examples.slice(0, 2).map((ex, i) => (
              <Quote key={i} text={ex.quote} attribution={`${ex.role}, ${ex.account}`} />
            ))}
            <button onClick={() => onJumpTo('trends')} style={{
              marginTop: 18, fontFamily: fonts.mono, fontSize: 11,
              letterSpacing: '0.12em', textTransform: 'uppercase',
              background: 'transparent', border: `1px solid ${COLORS.ink}`,
              padding: '8px 14px', cursor: 'pointer', color: COLORS.ink,
            }}>See all trends →</button>
          </div>
        </>
      )}
    </div>
  );
};

const Trends = ({ data }) => {
  const [filter, setFilter] = useState('all');
  const filtered = useMemo(() => {
    if (filter === 'all') return data.trends;
    return data.trends.filter((t) => t.status === filter);
  }, [filter, data]);

  return (
    <div>
      <SectionHeader overline="Velocity & Cohort" title="Theme trends" count={`${filtered.length} clusters`} />
      <div style={{ display: 'flex', gap: 8, marginBottom: 24 }}>
        {['all', 'emerging', 'stable', 'fading'].map((f) => (
          <button key={f} onClick={() => setFilter(f)} style={{
            fontFamily: fonts.mono, fontSize: 10, letterSpacing: '0.1em',
            textTransform: 'uppercase',
            background: filter === f ? COLORS.ink : 'transparent',
            color: filter === f ? COLORS.paper : COLORS.ink,
            border: `1px solid ${COLORS.ink}`, padding: '6px 12px', cursor: 'pointer',
          }}>{f}</button>
        ))}
      </div>
      <div style={{ display: 'grid', gap: 1, background: COLORS.ink, border: `1px solid ${COLORS.ink}` }}>
        {filtered.map((t) => (
          <div key={t.canonical_id} style={{ background: COLORS.paper, padding: 24, display: 'grid', gridTemplateColumns: '1fr 200px', gap: 24 }}>
            <div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 8 }}>
                <Pill border={`1px solid ${COLORS.ink}66`}>{t.product_area}</Pill>
                <StatusPill status={t.status} />
              </div>
              <h3 style={{ fontFamily: fonts.display, fontSize: 22, fontWeight: 500, margin: '4px 0 14px', color: COLORS.ink, letterSpacing: '-0.01em' }}>{t.label}</h3>
              {t.examples.slice(0, 1).map((ex, i) => (
                <Quote key={i} text={ex.quote} attribution={`${ex.role}, ${ex.account}`} />
              ))}
            </div>
            <div style={{ borderLeft: `1px solid ${COLORS.ink}33`, paddingLeft: 20, display: 'flex', flexDirection: 'column', gap: 10 }}>
              <div>
                <div style={{ fontFamily: fonts.mono, fontSize: 9, letterSpacing: '0.12em', textTransform: 'uppercase', color: COLORS.inkMuted }}>Mentions (recent / prior)</div>
                <div style={{ fontFamily: fonts.display, fontSize: 28, lineHeight: 1, color: COLORS.ink, marginTop: 4 }}>
                  {t.recent_mentions}<span style={{ color: COLORS.inkMuted, fontSize: 18 }}> / {t.prior_mentions}</span>
                </div>
              </div>
              <div>
                <div style={{ fontFamily: fonts.mono, fontSize: 9, letterSpacing: '0.12em', textTransform: 'uppercase', color: COLORS.inkMuted }}>Accounts (recent)</div>
                <div style={{ fontFamily: fonts.display, fontSize: 22, lineHeight: 1, color: COLORS.ink, marginTop: 4 }}>{t.recent_account_count}</div>
              </div>
              <div>
                <div style={{ fontFamily: fonts.mono, fontSize: 9, letterSpacing: '0.12em', textTransform: 'uppercase', color: COLORS.inkMuted, marginBottom: 4 }}>Sentiment</div>
                <SentimentBar sentiments={t.sentiment_distribution} total={Object.values(t.sentiment_distribution).reduce((s, v) => s + v, 0)} />
              </div>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
};

const PainPoints = ({ data }) => (
  <div>
    <SectionHeader overline="Severity-weighted ranking" title="Top pain points" count={`${data.top_pain_points.length} entries`} />
    <div style={{ display: 'flex', flexDirection: 'column', gap: 0 }}>
      {data.top_pain_points.map((pp, idx) => (
        <div key={idx} style={{
          padding: '20px 0',
          borderBottom: idx === data.top_pain_points.length - 1 ? 'none' : `1px solid ${COLORS.ink}22`,
          display: 'grid', gridTemplateColumns: '40px 1fr 120px', gap: 20, alignItems: 'flex-start',
        }}>
          <div style={{ fontFamily: fonts.display, fontSize: 32, color: COLORS.inkMuted, lineHeight: 1 }}>
            {String(idx + 1).padStart(2, '0')}
          </div>
          <div>
            <div style={{ display: 'flex', gap: 8, marginBottom: 8 }}>
              <Pill border={`1px solid ${COLORS.ink}66`}>{pp.product_area}</Pill>
              <SeverityPill severity={pp.severity} />
            </div>
            <div style={{ fontFamily: fonts.body, fontSize: 15, lineHeight: 1.4, color: COLORS.ink, marginBottom: 8 }}>
              {pp.pain_point}
            </div>
            {pp.examples.slice(0, 1).map((ex, i) => (
              <Quote key={i} text={ex.quote} attribution={ex.account} />
            ))}
          </div>
          <div style={{ textAlign: 'right' }}>
            <div style={{ fontFamily: fonts.mono, fontSize: 9, letterSpacing: '0.12em', textTransform: 'uppercase', color: COLORS.inkMuted }}>Weighted score</div>
            <div style={{ fontFamily: fonts.display, fontSize: 36, lineHeight: 1, color: pp.severity === 'critical' ? COLORS.oxblood : COLORS.ink }}>
              {pp.weighted_score}
            </div>
          </div>
        </div>
      ))}
    </div>
  </div>
);

const FeatureRequests = ({ data }) => (
  <div>
    <SectionHeader overline="Aggregated by canonical theme" title="Feature requests" count={`${data.top_feature_requests.length} entries`} />
    <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 1, background: COLORS.ink, border: `1px solid ${COLORS.ink}` }}>
      {data.top_feature_requests.map((r, idx) => (
        <div key={idx} style={{ background: COLORS.paper, padding: 22 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', marginBottom: 10 }}>
            <Pill border={`1px solid ${COLORS.ink}66`}>{r.product_area}</Pill>
            <div style={{ fontFamily: fonts.mono, fontSize: 10, color: COLORS.inkMuted, letterSpacing: '0.08em' }}>
              {r.unique_accounts} {r.unique_accounts === 1 ? 'account' : 'accounts'}
            </div>
          </div>
          <div style={{ fontFamily: fonts.display, fontSize: 18, fontWeight: 500, lineHeight: 1.3, color: COLORS.ink, marginBottom: 10 }}>
            {r.request}
          </div>
          {r.examples.slice(0, 1).map((ex, i) => (
            <Quote key={i} text={ex.quote} attribution={ex.account} />
          ))}
        </div>
      ))}
    </div>
  </div>
);

const Conversations = ({ data }) => {
  const [selected, setSelected] = useState(null);
  return (
    <div>
      <SectionHeader overline="Source Stream" title="All conversations" count={`${data.conversations.length} entries`} />
      <table style={{ width: '100%', borderCollapse: 'collapse', fontFamily: fonts.body, fontSize: 13 }}>
        <thead>
          <tr style={{ borderBottom: `1px solid ${COLORS.ink}`, textAlign: 'left' }}>
            {['Date', 'Source', 'Type', 'Account', 'Sentiment', 'Summary'].map((h) => (
              <th key={h} style={{
                padding: '10px 8px', fontFamily: fonts.mono, fontSize: 9,
                letterSpacing: '0.15em', textTransform: 'uppercase',
                color: COLORS.inkMuted, fontWeight: 600,
              }}>{h}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {data.conversations.map((c) => (
            <tr key={c.conversation_id} onClick={() => setSelected(c)}
              style={{
                borderBottom: `1px solid ${COLORS.ink}1A`, cursor: 'pointer',
                background: selected?.conversation_id === c.conversation_id ? COLORS.bgAlt : 'transparent',
              }}>
              <td style={{ padding: '12px 8px', fontFamily: fonts.mono, fontSize: 11, color: COLORS.inkMuted }}>{c.date}</td>
              <td style={{ padding: '12px 8px' }}><Pill border={`1px solid ${COLORS.ink}33`}>{c.source}</Pill></td>
              <td style={{ padding: '12px 8px', fontSize: 12, color: COLORS.ink }}>{c.type}</td>
              <td style={{ padding: '12px 8px', fontSize: 12, color: COLORS.ink, maxWidth: 200 }}>{c.account}</td>
              <td style={{ padding: '12px 8px' }}>
                <span style={{ width: 10, height: 10, display: 'inline-block', background: SENTIMENT_COLOR[c.overall_sentiment], marginRight: 6 }} />
                <span style={{ fontFamily: fonts.mono, fontSize: 10, letterSpacing: '0.08em', textTransform: 'uppercase' }}>{c.overall_sentiment}</span>
              </td>
              <td style={{ padding: '12px 8px', fontSize: 12, color: COLORS.inkMuted, maxWidth: 400 }}>{c.summary}</td>
            </tr>
          ))}
        </tbody>
      </table>

      {selected && (
        <div style={{ marginTop: 32, padding: 24, border: `1px solid ${COLORS.ink}`, background: COLORS.paper }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', marginBottom: 12 }}>
            <h3 style={{ fontFamily: fonts.display, fontSize: 22, margin: 0, color: COLORS.ink }}>{selected.account}</h3>
            <button onClick={() => setSelected(null)} style={{ background: 'transparent', border: 'none', cursor: 'pointer', fontFamily: fonts.mono, fontSize: 11 }}>close ×</button>
          </div>
          <div style={{ fontFamily: fonts.mono, fontSize: 10, letterSpacing: '0.12em', textTransform: 'uppercase', color: COLORS.inkMuted, marginBottom: 12 }}>
            {selected.source} · {selected.type} · {selected.date}
          </div>
          <p style={{ fontFamily: fonts.body, fontSize: 14, lineHeight: 1.6, color: COLORS.ink, margin: 0 }}>
            {selected.summary}
          </p>
        </div>
      )}
    </div>
  );
};

// ----------------------------------------------------------------------------
// Root component — fetches payload from the Vite dev middleware
// ----------------------------------------------------------------------------

export default function Dashboard() {
  const [tab, setTab] = useState('overview');
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    fetch('/api/payload')
      .then((r) => r.ok ? r.json() : Promise.reject(r))
      .then(setData)
      .catch(async (r) => {
        try {
          const e = await r.json();
          setError(e.error || 'Could not load payload');
        } catch {
          setError('Could not load payload — run `python pipeline/pipeline.py` first.');
        }
      });
  }, []);

  if (error) {
    return (
      <div style={{ padding: 40, fontFamily: fonts.body, color: COLORS.ink }}>
        <h1 style={{ fontFamily: fonts.display }}>Pipeline output not found</h1>
        <p style={{ color: COLORS.inkMuted }}>{error}</p>
        <pre style={{ background: COLORS.paper, padding: 16, fontFamily: fonts.mono, fontSize: 12 }}>
{`# From repo root:
python pipeline/pipeline.py`}
        </pre>
      </div>
    );
  }

  if (!data) {
    return <div style={{ padding: 40, fontFamily: fonts.body, color: COLORS.inkMuted }}>Loading…</div>;
  }

  return (
    <div style={{
      background: COLORS.bg, minHeight: '100vh',
      fontFamily: fonts.body, color: COLORS.ink, paddingBottom: 80,
    }}>
      <header style={{ borderBottom: `2px solid ${COLORS.ink}`, padding: '24px 40px 16px' }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-end' }}>
          <div>
            <div style={{ fontFamily: fonts.mono, fontSize: 10, letterSpacing: '0.25em', textTransform: 'uppercase', color: COLORS.inkMuted, marginBottom: 4 }}>
              Laurel · Voice of Customer
            </div>
            <h1 style={{
              fontFamily: fonts.display, fontSize: 56, fontWeight: 500,
              lineHeight: 0.95, letterSpacing: '-0.025em', margin: 0, color: COLORS.ink,
            }}>
              The <em style={{ fontStyle: 'italic', color: COLORS.oxblood }}>Insights</em> Brief
            </h1>
          </div>
          <div style={{ textAlign: 'right' }}>
            <div style={{ fontFamily: fonts.mono, fontSize: 10, letterSpacing: '0.15em', textTransform: 'uppercase', color: COLORS.inkMuted }}>
              {data.conversations.length > 0 && `Week of ${data.conversations.slice(-1)[0].date}–${data.conversations[0].date}`}
            </div>
            <div style={{ fontFamily: fonts.body, fontSize: 11, color: COLORS.inkMuted, marginTop: 4 }}>
              Generated {new Date(data.generated_at).toLocaleString()}
            </div>
          </div>
        </div>
      </header>

      <nav style={{ borderBottom: `1px solid ${COLORS.ink}33`, padding: '0 40px' }}>
        <div style={{ display: 'flex', gap: 32 }}>
          {TABS.map((t) => (
            <button key={t.id} onClick={() => setTab(t.id)} style={{
              fontFamily: fonts.mono, fontSize: 11, letterSpacing: '0.15em',
              textTransform: 'uppercase', background: 'transparent', border: 'none',
              borderBottom: tab === t.id ? `2px solid ${COLORS.oxblood}` : '2px solid transparent',
              padding: '14px 0', cursor: 'pointer',
              color: tab === t.id ? COLORS.ink : COLORS.inkMuted, marginBottom: -1,
            }}>{t.label}</button>
          ))}
        </div>
      </nav>

      <main style={{ padding: '40px' }}>
        {tab === 'overview' && <Overview data={data} onJumpTo={setTab} />}
        {tab === 'trends' && <Trends data={data} />}
        {tab === 'pain' && <PainPoints data={data} />}
        {tab === 'requests' && <FeatureRequests data={data} />}
        {tab === 'conversations' && <Conversations data={data} />}
      </main>

      <footer style={{ borderTop: `1px solid ${COLORS.ink}`, padding: '20px 40px', display: 'flex', justifyContent: 'space-between' }}>
        <div style={{ fontFamily: fonts.mono, fontSize: 10, letterSpacing: '0.15em', textTransform: 'uppercase', color: COLORS.inkMuted }}>
          Source: Gong, Zendesk, Intercom · {data.totals.conversations} conversations · {data.totals.themes} themes · pipeline v0.1
        </div>
        <div style={{ fontFamily: fonts.mono, fontSize: 10, color: COLORS.inkMuted }}>
          {data.totals.review_queue} item{data.totals.review_queue === 1 ? '' : 's'} in review queue
        </div>
      </footer>
    </div>
  );
}
