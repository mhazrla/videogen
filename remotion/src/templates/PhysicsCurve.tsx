import React from "react";
import { Easing, interpolate, useCurrentFrame, useVideoConfig } from "remotion";
import { THEME } from "../theme";
import { CanvasFormat, PhysicsCurveData } from "../types";

interface Props {
  data: PhysicsCurveData;
  canvasFormat: CanvasFormat;
}

export const PhysicsCurve: React.FC<Props> = ({ data, canvasFormat }) => {
  const frame = useCurrentFrame();
  const { durationInFrames } = useVideoConfig();
  const isPortrait = canvasFormat === "portrait";

  const chartW = isPortrait ? 900 : 1560;
  const chartH = isPortrait ? 560 : 540;
  const padL = 96;
  const padR = 48;
  const padT = 36;
  const padB = 72;
  const plotW = chartW - padL - padR;
  const plotH = chartH - padT - padB;

  const seriesList = Array.isArray(data?.series) ? data.series.slice(0, 2) : [];
  const allPoints = seriesList.flatMap((s) => s.points || []);
  const xMin = data?.xMin ?? Math.min(0, ...allPoints.map((p) => p.x));
  const xMax = data?.xMax ?? Math.max(1, ...allPoints.map((p) => p.x));
  const yMin = data?.yMin ?? Math.min(0, ...allPoints.map((p) => p.y));
  const yMax = data?.yMax ?? Math.max(1, ...allPoints.map((p) => p.y));
  const xSpan = Math.max(1e-6, xMax - xMin);
  const ySpan = Math.max(1e-6, yMax - yMin);

  const mapX = (x: number) => padL + ((x - xMin) / xSpan) * plotW;
  const mapY = (y: number) => padT + plotH - ((y - yMin) / ySpan) * plotH;

  const drawProg = interpolate(
    frame,
    [0, Math.max(18, Math.round(durationInFrames * 0.68))],
    [0.08, 1],
    {
      extrapolateLeft: "clamp",
      extrapolateRight: "clamp",
      easing: Easing.out(Easing.cubic),
    }
  );

  return (
    <div
      style={{
        display: "flex",
        flexDirection: "column",
        gap: isPortrait ? 16 : 20,
        height: "100%",
        justifyContent: isPortrait ? "flex-start" : "center",
        paddingTop: isPortrait ? 120 : 0,
        paddingBottom: isPortrait ? 520 : 0,
      }}
    >
      {data?.title ? (
        <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
          <div style={{ fontSize: isPortrait ? 32 : 40, fontWeight: 700, color: THEME.ink }}>
            {data.title}
          </div>
          {data?.subtitle ? (
            <div style={{ fontSize: isPortrait ? 18 : 22, color: THEME.muted }}>
              {data.subtitle}
            </div>
          ) : null}
        </div>
      ) : null}

      <div
        style={{
          backgroundColor: THEME.surface,
          border: `1px solid ${THEME.grid}`,
          borderRadius: 10,
          padding: isPortrait ? 16 : 24,
        }}
      >
        <svg
          width="100%"
          viewBox={`0 0 ${chartW} ${chartH}`}
          style={{ display: "block", overflow: "visible" }}
        >
          {/* Grid lines */}
          {[0, 0.25, 0.5, 0.75, 1].map((t, idx) => {
            const gy = padT + plotH * t;
            const gx = padL + plotW * t;
            return (
              <g key={idx}>
                <line x1={padL} y1={gy} x2={padL + plotW} y2={gy} stroke={THEME.grid} strokeWidth={1} />
                <line x1={gx} y1={padT} x2={gx} y2={padT + plotH} stroke={THEME.grid} strokeWidth={1} />
              </g>
            );
          })}

          {/* Safe operating band */}
          {data?.safeBand ? (
            (() => {
              const yTop = mapY(Math.min(yMax, data.safeBand.yMax));
              const yBot = mapY(Math.max(yMin, data.safeBand.yMin));
              const h = Math.max(4, yBot - yTop);
              return (
                <g>
                  <rect
                    x={padL}
                    y={yTop}
                    width={plotW}
                    height={h}
                    fill="rgba(56, 189, 248, 0.14)"
                    stroke={THEME.cyan}
                    strokeWidth={1}
                    strokeDasharray="6 4"
                  />
                  {data.safeBand.label ? (
                    <text
                      x={padL + 14}
                      y={yTop + 22}
                      fill={THEME.cyan}
                      fontFamily={THEME.fontMono}
                      fontSize={16}
                      fontWeight={700}
                    >
                      {data.safeBand.label}
                    </text>
                  ) : null}
                </g>
              );
            })()
          ) : null}

          {/* Axes */}
          <line x1={padL} y1={padT} x2={padL} y2={padT + plotH} stroke={THEME.muted} strokeWidth={2} />
          <line x1={padL} y1={padT + plotH} x2={padL + plotW} y2={padT + plotH} stroke={THEME.muted} strokeWidth={2} />

          {/* Axis labels */}
          <text
            x={padL + plotW / 2}
            y={chartH - 16}
            textAnchor="middle"
            fill={THEME.muted}
            fontFamily={THEME.fontMono}
            fontSize={18}
          >
            {data?.xLabel || "X"}
          </text>
          <text
            x={28}
            y={padT + plotH / 2}
            textAnchor="middle"
            fill={THEME.muted}
            fontFamily={THEME.fontMono}
            fontSize={18}
            transform={`rotate(-90 28 ${padT + plotH / 2})`}
          >
            {data?.yLabel || "Y"}
          </text>

          {/* Animated SVG curves */}
          {seriesList.map((series, sIdx) => {
            const pts = series.points || [];
            if (pts.length < 2) return null;
            const color = series.color === "amber" ? THEME.amber : THEME.cyan;
            const d = pts
              .map((p, i) => `${i === 0 ? "M" : "L"} ${mapX(p.x).toFixed(1)} ${mapY(p.y).toFixed(1)}`)
              .join(" ");
            const pathLen = 2200;
            const dashOffset = (1 - drawProg) * pathLen;

            // Interpolate tracer along points
            const fIdx = Math.min(pts.length - 1, drawProg * (pts.length - 1));
            const i0 = Math.floor(fIdx);
            const i1 = Math.min(pts.length - 1, i0 + 1);
            const frac = fIdx - i0;
            const tx = mapX(pts[i0].x + (pts[i1].x - pts[i0].x) * frac);
            const ty = mapY(pts[i0].y + (pts[i1].y - pts[i0].y) * frac);

            return (
              <g key={sIdx}>
                <path
                  d={d}
                  fill="none"
                  stroke={color}
                  strokeWidth={4.5}
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  strokeDasharray={pathLen}
                  strokeDashoffset={dashOffset}
                />
                <circle cx={tx} cy={ty} r={12} fill={color} opacity={0.25} />
                <circle cx={tx} cy={ty} r={6} fill={color} />
                {series.calloutValue && drawProg > 0.75 ? (
                  (() => {
                    const txt = String(series.calloutValue);
                    const badgeW = Math.max(160, Math.min(360, txt.length * 10.5 + 32));
                    const badgeX = Math.max(padL + 8, Math.min(chartW - badgeW - 18, tx + 14));
                    const badgeY = Math.max(padT + 8, Math.min(padT + plotH - 42, ty - 22));
                    return (
                      <g>
                        <rect
                          x={badgeX}
                          y={badgeY}
                          width={badgeW}
                          height={36}
                          rx={4}
                          fill={THEME.bg}
                          stroke={color}
                          strokeWidth={1.5}
                        />
                        <text
                          x={badgeX + badgeW / 2}
                          y={badgeY + 23}
                          textAnchor="middle"
                          fill={color}
                          fontFamily={THEME.fontMono}
                          fontSize={16}
                          fontWeight={700}
                        >
                          {txt}
                        </text>
                      </g>
                    );
                  })()
                ) : null}
              </g>
            );
          })}
        </svg>
      </div>
    </div>
  );
};
