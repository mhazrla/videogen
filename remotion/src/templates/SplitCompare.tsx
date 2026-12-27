import React from "react";
import { Easing, interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { THEME } from "../theme";
import { CanvasFormat, SplitCompareData, SplitCompareSide } from "../types";

interface Props {
  data: SplitCompareData;
  canvasFormat: CanvasFormat;
}

export const SplitCompare: React.FC<Props> = ({ data, canvasFormat }) => {
  const frame = useCurrentFrame();
  const { fps, durationInFrames } = useVideoConfig();
  const isPortrait = canvasFormat === "portrait";

  const left = data?.left || {
    title: "SYSTEM A",
    badge: "STANDARD",
    keyMetric: "0%",
    bulletPoints: [],
    accent: "cyan",
  };
  const right = data?.right || {
    title: "SYSTEM B",
    badge: "COMPARISON",
    keyMetric: "+2%",
    bulletPoints: [],
    accent: "amber",
  };

  const renderPanel = (side: SplitCompareSide, defaultAccent: "cyan" | "amber", delay: number) => {
    const prog = spring({
      frame: Math.max(0, frame - delay),
      fps,
      config: { damping: 24, stiffness: 130 },
    });
    const accentColor = (side.accent || defaultAccent) === "amber" ? THEME.amber : THEME.cyan;
    const barPct = typeof side.barPct === "number" ? Math.max(8, Math.min(100, side.barPct)) : 75;
    const barAnim = interpolate(
      frame,
      [delay + 6, Math.max(delay + 18, Math.round(durationInFrames * 0.6))],
      [0, barPct],
      {
        extrapolateLeft: "clamp",
        extrapolateRight: "clamp",
        easing: Easing.out(Easing.cubic),
      }
    );

    return (
      <div
        style={{
          flex: 1,
          backgroundColor: THEME.surface,
          border: `1px solid ${THEME.grid}`,
          borderTop: `4px solid ${accentColor}`,
          borderRadius: 8,
          padding: isPortrait ? "18px 22px" : "28px 32px",
          display: "flex",
          flexDirection: "column",
          justifyContent: "space-between",
          gap: isPortrait ? 10 : 18,
          opacity: prog,
          transform: `translateY(${((1 - prog) * 18).toFixed(2)}px)`,
        }}
      >
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <span
            style={{
              alignSelf: "flex-start",
              fontFamily: THEME.fontMono,
              fontSize: isPortrait ? 13 : 15,
              fontWeight: 700,
              color: accentColor,
              letterSpacing: "0.1em",
              textTransform: "uppercase",
              border: `1px solid ${accentColor}`,
              borderRadius: 4,
              padding: "3px 10px",
            }}
          >
            {side.badge}
          </span>
          <div
            style={{
              fontSize: isPortrait ? 24 : 28,
              fontWeight: 700,
              color: THEME.ink,
              lineHeight: 1.2,
            }}
          >
            {side.title}
          </div>
        </div>

        <div
          style={{
            fontFamily: THEME.fontMono,
            fontSize: isPortrait ? 44 : 62,
            fontWeight: 800,
            color: accentColor,
            fontVariantNumeric: "tabular-nums",
            lineHeight: 1.05,
          }}
        >
          {side.keyMetric}
        </div>

        <div
          style={{
            width: "100%",
            height: isPortrait ? 10 : 14,
            backgroundColor: THEME.bg,
            border: `1px solid ${THEME.grid}`,
            borderRadius: 3,
            overflow: "hidden",
          }}
        >
          <div
            style={{
              width: `${barAnim.toFixed(2)}%`,
              height: "100%",
              backgroundColor: accentColor,
            }}
          />
        </div>

        <div style={{ display: "flex", flexDirection: "column", gap: isPortrait ? 6 : 10 }}>
          {(side.bulletPoints || []).slice(0, 3).map((pt, idx) => (
            <div
              key={idx}
              style={{
                display: "flex",
                alignItems: "flex-start",
                gap: 10,
                fontSize: isPortrait ? 17 : 20,
                color: THEME.muted,
                lineHeight: 1.3,
              }}
            >
              <span style={{ color: accentColor, fontWeight: 700 }}>▸</span>
              <span>{pt}</span>
            </div>
          ))}
        </div>
      </div>
    );
  };

  return (
    <div
      style={{
        display: "flex",
        flexDirection: "column",
        gap: isPortrait ? 16 : 24,
        height: "100%",
        justifyContent: isPortrait ? "flex-start" : "center",
        paddingTop: isPortrait ? 120 : 0,
        paddingBottom: isPortrait ? 520 : 0,
      }}
    >
      {data?.title ? (
        <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
          <div
            style={{
              fontSize: isPortrait ? 32 : 40,
              fontWeight: 700,
              color: THEME.ink,
              lineHeight: 1.15,
            }}
          >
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
          display: "flex",
          flexDirection: isPortrait ? "column" : "row",
          alignItems: "stretch",
          gap: isPortrait ? 14 : 24,
        }}
      >
        {renderPanel(left, "cyan", 2)}
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            flexShrink: 0,
          }}
        >
          <div
            style={{
              fontFamily: THEME.fontMono,
              fontSize: isPortrait ? 16 : 20,
              fontWeight: 800,
              color: THEME.ink,
              backgroundColor: THEME.bg,
              border: `1px solid ${THEME.grid}`,
              borderRadius: "50%",
              width: isPortrait ? 44 : 56,
              height: isPortrait ? 44 : 56,
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
            }}
          >
            VS
          </div>
        </div>
        {renderPanel(right, "amber", 8)}
      </div>
    </div>
  );
};
