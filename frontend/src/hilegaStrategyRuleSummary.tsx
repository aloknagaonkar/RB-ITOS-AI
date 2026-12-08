export const BODY60_LIVE_VERSION = 'rsi-two-route-1.4.0-3m-body60-zone-followup-old-directional'

export default function HilegaStrategyRuleSummary({version}:{version?:string}) {
  if(version!==BODY60_LIVE_VERSION)return <p>Combined Hilega on completed 3-minute candles: current RSI routes operate outside both EMA zones; the old Hilega setup and confirmation operate inside a zone. Each trade keeps its entry route’s own exit policy throughout its lifecycle. Current-route trades use current exits; old-route trades use old RSI9/EMA3/WMA21 exits. Existing trade cards and manual controls remain below.</p>
  return <div aria-label="Current live strategy rules">
    <p><strong>Normal BODY60 + zone follow-up + old Hilega in-zone</strong><br/>Version: {version} · Completed 3-minute candles · Exit-first processing.</p>
    <details>
      <summary>View current entry, confirmation and exit rules</summary>
      <div style={{overflowX:'auto'}}><table>
        <thead><tr><th>Rule</th><th>CE / bullish</th><th>PE / bearish</th></tr></thead>
        <tbody>
          <tr><th>Normal Route</th><td>Green; close above EMA30 High; at least 2 of RSI5/9/14/21/28 above 55; WMA21(RSI9) above 50.</td><td>Red; close below EMA30 Low; at least 2 of RSI5/9/14/21/28 below 45; WMA21(RSI9) below 50.</td></tr>
          <tr><th>Normal signal strength</th><td>Body ≥60% of range; each wick ≤body; upper wick ≤20% of range.</td><td>Body ≥60% of range; each wick ≤body; lower wick ≤20% of range.</td></tr>
          <tr><th>Normal zone-clearance follow-up</th><td>After an already-qualified signal touches/crosses a zone and closes above it, the immediately next completed candle must be green and close strictly above the original signal high.</td><td>After an already-qualified signal touches/crosses a zone and closes below it, the immediately next completed candle must be red and close strictly below the original signal low.</td></tr>
          <tr><th>Follow-up wick and gates</th><td>Upper wick ≤own body; lower wick unrestricted. No minimum body percentage. Normal RSI/WMA/EMA30 gates still required; close outside both zones.</td><td>Lower wick ≤own body; upper wick unrestricted. No minimum body percentage. Normal RSI/WMA/EMA30 gates still required; close outside both zones.</td></tr>
          <tr><th>Direct entry / failed follow-up</th><td colSpan={2}>A qualified Normal candle wholly outside the zones without touching them can enter directly. A failed immediate follow-up cancels the pending clearance setup. WMA bypass is disabled.</td></tr>
          <tr><th>EMA zones</th><td colSpan={2}>Inclusive intervals between EMA10 High and EMA30 Low, and between EMA10 Low and EMA30 High; endpoints sorted. Normal entries must close outside both.</td></tr>
          <tr><th>Old Hilega in-zone</th><td colSpan={2}>Original setup and confirmation closes must each be inside an EMA zone. Native RSI9 / EMA3(RSI9) / WMA21(RSI9), EMA10 direction, setup strength and directional confirmation checks remain. Signal-close/midpoint price comparison is waived. No added BODY60 or wick filter on old-route candles.</td></tr>
          <tr><th>Normal exits</th><td>RSI5 and RSI9 below 50; original signal midpoint and all-three exit checks retained. Qualified opposite entry or session cutoff can also exit.</td><td>RSI5 and RSI9 above 50; original signal midpoint and all-three exit checks retained. Qualified opposite entry or session cutoff can also exit.</td></tr>
          <tr><th>Old-route exits</th><td>RSI9 and EMA3(RSI9) both below WMA21(RSI9).</td><td>RSI9 and EMA3(RSI9) both above WMA21(RSI9), with WMA21 above 40; native fully confirmed bullish exception retained.</td></tr>
        </tbody>
      </table></div>
      <p>Each trade keeps its entry route’s exit policy even if price moves between zones. Normal clearance entries retain the original signal midpoint. Session cutoff: 15:30 IST. Body percentage = |close − open| ÷ (high − low) ×100. Zero-range Normal signal candles are rejected.</p>
    </details>
  </div>
}
