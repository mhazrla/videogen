import React from "react";
import { Easing, interpolate, useCurrentFrame, useVideoConfig } from "remotion";
import { THEME } from "../theme";
import { CanvasFormat, MetricCounterData } from "../types";

interface Props {
  data: MetricCounterData;
  canvasFormat: CanvasFormat;
}

function inferDecimals(val: number): number {
  if (!Number.isFinite(val) || Math.floor(val) === val) return 0;
  const s = String(val);
  const dot = s.indexOf(".");
  return dot >= 0 ? Math.min(3, s.length - dot - 1) : 0;
}

export const MetricCounter: React.FC<Props> = ({ data, canvasFormat }) => {
  const frame = useCurrentFrame();
  const { durationInFrames } = useVideoConfig();
  const isPortrait = canvasFormat === "portrait";

  const fromVal = typeof data?.from === "number" ? data.from : 0;
  const toVal = typeof data?.to === "number" ? data.to : 0;
  const inferred = Math.max(inferDecimals(fromVal), inferDecimals(toVal));
  const decimals = typeof data?.decimals === "number" ? data.decimals : inferred;

  const startFrame = Math.round(durationInFrames * 0.08);
  const endFrame = Math.max(startFrame + 15, Math.round(durationInFrames * 0.65));

  const progress = interpolate(frame, [startFrame, endFrame], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.cubic),
  });

  const currentVal = fromVal + (toVal - fromVal) * progress;
  const formatted = currentVal.toLocaleString("en-US", {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  });

  const hasSecondary = Boolean(data?.secondaryLabel || data?.secondaryValue);
  const secondaryOpacity = interpolate(
    frame,
    [Math.round(durationInFrames * 0.35), Math.round(durationInFrames * 0.55)],
    [0, 1],
    {
      extrapolateLeft: "clamp",
      extrapolateRight: "clamp",
      easing: Easing.out(Easing.cubic),
    }
  );

  const bars = Array.isArray(data?.bars) ? data.bars.slice(0, 3) : [];
  const hasDelta = Boolean(
    data?.deltaText &&
      String(data.deltaText).trim() &&
      (data?.showDelta === true || Boolean(data?.deltaLabel && String(data.deltaLabel).trim()))
  );
  const hasExtra = hasDelta || bars.length > 0;
  const showLandscapeSplit = !isPortrait && hasExtra;
  const maxBar = Math.max(
    1,
    ...bars.map((b) => (typeof b.value === "number" ? Math.abs(b.value) : 0))
  );

  const renderRightPanel = (compact: boolean) => (
    <div
      style={{
        backgroundColor: THEME.bg,
        border: `1px solid ${THEME.grid}`,
        borderRadius: 8,
        padding: compact ? "14px 18px" : "32px 36px",
        display: "flex",
        flexDirection: "column",
        justifyContent: "center",
        gap: compact ? 10 : 26,
      }}
    >
      {hasDelta ? (
        <div
          style={{
            display: "flex",
            flexDirection: "column",
            gap: 8,
            paddingBottom: bars.length > 0 ? (compact ? 14 : 20) : 0,
            borderBottom: bars.length > 0 ? `1px solid ${THEME.grid}` : "none",
            opacity: secondaryOpacity,
          }}
        >
          {data?.deltaLabel ? (
            <span
              style={{
                fontFamily: THEME.fontMono,
                fontSize: compact ? 15 : 17,
                color: THEME.muted,
                letterSpacing: "0.12em",
                textTransform: "uppercase",
              }}
            >
              {data.deltaLabel}
            </span>
          ) : null}
          <span
            style={{
              fontFamily: THEME.fontMono,
              fontSize: compact ? 36 : 58,
              fontWeight: 800,
              fontVariantNumeric: "tabular-nums",
              color: String(data?.deltaText || "").trim().startsWith("-")
                ? THEME.cyan
                : THEME.amber,
              lineHeight: 1.05,
            }}
          >
            {data?.deltaText}
          </span>
        </div>
      ) : null}

      {bars.length > 0 ? (
        <div style={{ display: "flex", flexDirection: "column", gap: compact ? 14 : 18 }}>
          {bars.map((bar, idx) => {
            const bStart = Math.round(durationInFrames * (0.12 + idx * 0.08));
            const bEnd = Math.max(bStart + 12, Math.round(durationInFrames * 0.65));
            const bProg = interpolate(frame, [bStart, bEnd], [0, 1], {
              extrapolateLeft: "clamp",
              extrapolateRight: "clamp",
              easing: Easing.out(Easing.cubic),
            });
            const pct = Math.max(4, (Math.abs(bar.value || 0) / maxBar) * 100) * bProg;
            const color = bar.highlight ? THEME.amber : THEME.cyan;
            return (
              <div key={idx} style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "baseline",
                    gap: 12,
                  }}
                >
                  <span
                    style={{
                      fontSize: compact ? 18 : 20,
                      color: bar.highlight ? THEME.ink : THEME.muted,
                      fontWeight: bar.highlight ? 700 : 500,
                    }}
                  >
                    {bar.label}
                  </span>
                  <span
                    style={{
                      fontFamily: THEME.fontMono,
                      fontSize: compact ? 18 : 21,
                      fontWeight: 700,
                      fontVariantNumeric: "tabular-nums",
                      color,
                    }}
                  >
                    {((bar.value || 0) * bProg).toLocaleString("en-US", {
                      minimumFractionDigits: inferDecimals(bar.value || 0),
                      maximumFractionDigits: inferDecimals(bar.value || 0),
                    })}
                  </span>
                </div>
                <div
                  style={{
                    width: "100%",
                    height: compact ? 12 : 16,
                    backgroundColor: THEME.surface,
                    border: `1px solid ${THEME.grid}`,
                    borderRadius: 3,
                    overflow: "hidden",
                  }}
                >
                  <div
                    style={{
                      width: `${pct}%`,
                      height: "100%",
                      backgroundColor: color,
                      opacity: bar.highlight ? 0.95 : 0.78,
                    }}
                  />
                </div>
              </div>
            );
          })}
        </div>
      ) : null}
    </div>
  );

  return (
    <div
      style={{
        display: showLandscapeSplit ? "grid" : "flex",
        gridTemplateColumns: showLandscapeSplit ? "1.25fr 0.95fr" : undefined,
        flexDirection: showLandscapeSplit ? undefined : "column",
        alignItems: showLandscapeSplit ? "stretch" : undefined,
        gap: isPortrait ? 24 : showLandscapeSplit ? 48 : 32,
        backgroundColor: THEME.surface,
        border: `1px solid ${THEME.grid}`,
        borderLeft: `6px solid ${THEME.amber}`,
        borderRadius: 10,
        padding: isPortrait ? "40px 32px" : "56px 64px",
      }}
    >
      <div
        style={{
          display: "flex",
          flexDirection: "column",
          justifyContent: "center",
          gap: isPortrait ? 20 : 28,
        }}
      >
        {data?.title ? (
          <div
            style={{
              fontFamily: THEME.fontMono,
              fontSize: isPortrait ? 20 : 22,
              color: THEME.cyan,
              letterSpacing: "0.14em",
              textTransform: "uppercase",
            }}
          >
            {data.title}
          </div>
        ) : null}

        <div
          style={{
            fontFamily: THEME.fontMono,
            fontSize: isPortrait ? 68 : showLandscapeSplit ? 104 : 124,
            fontWeight: 800,
            lineHeight: 1.02,
            letterSpacing: "-0.02em",
            fontVariantNumeric: "tabular-nums",
            color: THEME.amber,
            wordBreak: "break-word",
          }}
        >
          {data?.prefix || ""}
          {formatted}
          {data?.suffix || ""}
        </div>

        <div
          style={{
            fontSize: isPortrait ? 26 : showLandscapeSplit ? 30 : 34,
            fontWeight: 600,
            color: THEME.ink,
            letterSpacing: "0.02em",
          }}
        >
          {data?.label || "MEASURED METRIC"}
        </div>

        {hasSecondary ? (
          <div
            style={{
              marginTop: 4,
              paddingTop: 20,
              borderTop: `1px solid ${THEME.grid}`,
              display: "flex",
              flexDirection: isPortrait ? "column" : "row",
              justifyContent: "space-between",
              alignItems: isPortrait ? "flex-start" : "center",
              gap: 12,
              opacity: secondaryOpacity,
            }}
          >
            <span
              style={{
                fontFamily: THEME.fontMono,
                fontSize: isPortrait ? 18 : 20,
                color: THEME.muted,
                letterSpacing: "0.08em",
                textTransform: "uppercase",
              }}
            >
              {data.secondaryLabel || "BASELINE"}
            </span>
            <span
              style={{
                fontFamily: THEME.fontMono,
                fontSize: isPortrait ? 24 : 28,
                fontWeight: 700,
                color: THEME.cyan,
                fontVariantNumeric: "tabular-nums",
              }}
            >
              {data.secondaryValue || ""}
            </span>
          </div>
        ) : null}
      </div>

      {showLandscapeSplit ? renderRightPanel(false) : null}
      {isPortrait && hasExtra ? renderRightPanel(true) : null}
    </div>
  );
};
