import React from "react";
import { Easing, interpolate, useCurrentFrame, useVideoConfig } from "remotion";
import { THEME } from "../theme";
import { CanvasFormat, ScaleComparisonData } from "../types";

interface Props {
  data: ScaleComparisonData;
  canvasFormat: CanvasFormat;
}

function inferDecimals(val: number): number {
  if (!Number.isFinite(val) || Math.floor(val) === val) return 0;
  const s = String(val);
  const dot = s.indexOf(".");
  return dot >= 0 ? Math.min(3, s.length - dot - 1) : 0;
}

export const ScaleComparison: React.FC<Props> = ({ data, canvasFormat }) => {
  const frame = useCurrentFrame();
  const { durationInFrames } = useVideoConfig();
  const isPortrait = canvasFormat === "portrait";

  const items = Array.isArray(data?.items) ? data.items.slice(0, 4) : [];
  const maxVal = Math.max(
    1e-6,
    ...items.map((it) => (typeof it.value === "number" ? Math.abs(it.value) : 0))
  );

  const ticks = [0, 0.25, 0.5, 0.75, 1];

  return (
    <div
      style={{
        display: "flex",
        flexDirection: "column",
        gap: isPortrait ? 32 : 28,
        backgroundColor: THEME.surface,
        border: `1px solid ${THEME.grid}`,
        borderRadius: 10,
        padding: isPortrait ? "40px 32px" : "48px 56px",
      }}
    >
      <div>
        <div
          style={{
            fontFamily: THEME.fontMono,
            fontSize: isPortrait ? 18 : 20,
            color: THEME.cyan,
            letterSpacing: "0.14em",
            textTransform: "uppercase",
            marginBottom: 8,
          }}
        >
          SCALE COMPARISON
        </div>
        <div
          style={{
            fontSize: isPortrait ? 40 : 48,
            fontWeight: 700,
            color: THEME.ink,
            lineHeight: 1.15,
          }}
        >
          {data?.title || "Engineering Scale"}
        </div>
        {data?.subtitle ? (
          <div
            style={{
              marginTop: 10,
              fontSize: isPortrait ? 22 : 24,
              color: THEME.muted,
            }}
          >
            {data.subtitle}
          </div>
        ) : null}
      </div>

      {/* Ruler axis */}
      <div
        style={{
          position: "relative",
          height: 22,
          borderBottom: `1px solid ${THEME.grid}`,
          marginBottom: 4,
        }}
      >
        {ticks.map((t, idx) => (
          <div
            key={idx}
            style={{
              position: "absolute",
              left: `${t * 100}%`,
              bottom: 0,
              width: 1,
              height: t === 0 || t === 1 ? 14 : 8,
              backgroundColor: THEME.muted,
              opacity: 0.6,
            }}
          />
        ))}
      </div>

      {/* Animated bars */}
      <div style={{ display: "flex", flexDirection: "column", gap: isPortrait ? 28 : 26 }}>
        {items.map((item, idx) => {
          const staggerStart = Math.round(idx * durationInFrames * 0.08);
          const animEnd = Math.max(
            staggerStart + 12,
            Math.round(durationInFrames * 0.55)
          );
          const progress = interpolate(frame, [staggerStart, animEnd], [0, 1], {
            extrapolateLeft: "clamp",
            extrapolateRight: "clamp",
            easing: Easing.out(Easing.cubic),
          });

          const targetPct = Math.max(
            2,
            (Math.abs(item.value || 0) / maxVal) * 100
          );
          const currentPct = targetPct * progress;
          const displayVal = (item.value || 0) * progress;
          const barColor = item.highlight ? THEME.amber : THEME.cyan;

          return (
            <div key={idx} style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              <div
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "baseline",
                  gap: 16,
                }}
              >
                <span
                  style={{
                    fontSize: isPortrait ? 24 : 26,
                    fontWeight: item.highlight ? 700 : 500,
                    color: item.highlight ? THEME.ink : THEME.muted,
                  }}
                >
                  {item.label}
                </span>
                <span
                  style={{
                    fontFamily: THEME.fontMono,
                    fontSize: isPortrait ? 26 : 30,
                    fontWeight: 700,
                    fontVariantNumeric: "tabular-nums",
                    color: barColor,
                    whiteSpace: "nowrap",
                  }}
                >
                  {displayVal.toLocaleString("en-US", {
                    minimumFractionDigits: inferDecimals(item.value || 0),
                    maximumFractionDigits: inferDecimals(item.value || 0),
                  })}
                  {item.unit ? ` ${item.unit}` : ""}
                </span>
              </div>

              <div
                style={{
                  width: "100%",
                  height: isPortrait ? 28 : 32,
                  backgroundColor: THEME.bg,
                  border: `1px solid ${THEME.grid}`,
                  borderRadius: 4,
                  overflow: "hidden",
                  position: "relative",
                }}
              >
                <div
                  style={{
                    width: `${currentPct}%`,
                    height: "100%",
                    backgroundColor: barColor,
                    opacity: item.highlight ? 0.95 : 0.8,
                  }}
                />
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
};
