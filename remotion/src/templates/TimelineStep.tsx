import React from "react";
import { Easing, interpolate, useCurrentFrame, useVideoConfig } from "remotion";
import { THEME } from "../theme";
import { CanvasFormat, TimelineStepData } from "../types";

interface Props {
  data: TimelineStepData;
  canvasFormat: CanvasFormat;
}

export const TimelineStep: React.FC<Props> = ({ data, canvasFormat }) => {
  const frame = useCurrentFrame();
  const { durationInFrames } = useVideoConfig();
  const isPortrait = canvasFormat === "portrait";

  const steps = Array.isArray(data?.steps) ? data.steps.slice(0, 5) : [];
  const lineProgress = interpolate(
    frame,
    [0, Math.max(15, Math.round(durationInFrames * 0.55))],
    [0, 1],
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
        gap: isPortrait ? 32 : 40,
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
          CHRONOLOGY
        </div>
        <div
          style={{
            fontSize: isPortrait ? 38 : 44,
            fontWeight: 700,
            color: THEME.ink,
          }}
        >
          {data?.title || "Engineering Timeline"}
        </div>
        {data?.subtitle ? (
          <div style={{ marginTop: 8, fontSize: 22, color: THEME.muted }}>
            {data.subtitle}
          </div>
        ) : null}
      </div>

      {isPortrait ? (
        /* Vertical layout for portrait 9:16 */
        <div style={{ position: "relative", paddingLeft: 44, display: "flex", flexDirection: "column", gap: 28 }}>
          <div
            style={{
              position: "absolute",
              left: 14,
              top: 10,
              bottom: 10,
              width: 3,
              backgroundColor: THEME.grid,
            }}
          />
          <div
            style={{
              position: "absolute",
              left: 14,
              top: 10,
              height: `${lineProgress * 92}%`,
              width: 3,
              backgroundColor: THEME.cyan,
            }}
          />

          {steps.map((step, idx) => {
            const nodeStart = Math.round(idx * durationInFrames * 0.1);
            const nodeOpacity = interpolate(frame, [nodeStart, nodeStart + 10], [0, 1], {
              extrapolateLeft: "clamp",
              extrapolateRight: "clamp",
              easing: Easing.out(Easing.cubic),
            });
            const color = step.active ? THEME.amber : THEME.cyan;

            return (
              <div key={idx} style={{ position: "relative", opacity: nodeOpacity }}>
                <div
                  style={{
                    position: "absolute",
                    left: -38,
                    top: 6,
                    width: 18,
                    height: 18,
                    borderRadius: "50%",
                    backgroundColor: step.active ? THEME.amber : THEME.bg,
                    border: `3px solid ${color}`,
                  }}
                />
                <div
                  style={{
                    fontFamily: THEME.fontMono,
                    fontSize: 22,
                    fontWeight: 700,
                    color,
                  }}
                >
                  {step.year}
                </div>
                <div style={{ fontSize: 26, fontWeight: 700, color: THEME.ink, marginTop: 2 }}>
                  {step.title}
                </div>
                {step.detail ? (
                  <div style={{ fontSize: 20, color: THEME.muted, marginTop: 4, lineHeight: 1.35 }}>
                    {step.detail}
                  </div>
                ) : null}
              </div>
            );
          })}
        </div>
      ) : (
        /* Horizontal layout for landscape 16:9 */
        <div style={{ position: "relative", paddingTop: 24 }}>
          <div
            style={{
              position: "absolute",
              top: 40,
              left: 24,
              right: 24,
              height: 3,
              backgroundColor: THEME.grid,
            }}
          />
          <div
            style={{
              position: "absolute",
              top: 40,
              left: 24,
              width: `${lineProgress * 96}%`,
              height: 3,
              backgroundColor: THEME.cyan,
            }}
          />

          <div
            style={{
              display: "grid",
              gridTemplateColumns: `repeat(${Math.max(1, steps.length)}, 1fr)`,
              gap: 24,
            }}
          >
            {steps.map((step, idx) => {
              const nodeStart = Math.round(idx * durationInFrames * 0.1);
              const nodeOpacity = interpolate(frame, [nodeStart, nodeStart + 12], [0, 1], {
                extrapolateLeft: "clamp",
                extrapolateRight: "clamp",
                easing: Easing.out(Easing.cubic),
              });
              const color = step.active ? THEME.amber : THEME.cyan;

              return (
                <div
                  key={idx}
                  style={{
                    display: "flex",
                    flexDirection: "column",
                    gap: 12,
                    opacity: nodeOpacity,
                  }}
                >
                  <div
                    style={{
                      width: 24,
                      height: 24,
                      borderRadius: "50%",
                      backgroundColor: step.active ? THEME.amber : THEME.bg,
                      border: `3px solid ${color}`,
                      zIndex: 2,
                      marginTop: 5,
                    }}
                  />
                  <div
                    style={{
                      fontFamily: THEME.fontMono,
                      fontSize: 26,
                      fontWeight: 700,
                      color,
                      marginTop: 8,
                    }}
                  >
                    {step.year}
                  </div>
                  <div
                    style={{
                      fontSize: 24,
                      fontWeight: 700,
                      color: THEME.ink,
                      lineHeight: 1.25,
                    }}
                  >
                    {step.title}
                  </div>
                  {step.detail ? (
                    <div
                      style={{
                        fontSize: 19,
                        color: THEME.muted,
                        lineHeight: 1.4,
                      }}
                    >
                      {step.detail}
                    </div>
                  ) : null}
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
};
