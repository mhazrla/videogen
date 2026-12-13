import React from "react";
import { Easing, interpolate, useCurrentFrame, useVideoConfig } from "remotion";
import { BlueprintCanvas, THEME } from "./theme";
import {
  LayeredSvgData,
  MetricCounterData,
  MotionDiagramProps,
  ProcessFlowData,
  ScaleComparisonData,
  TimelineStepData,
} from "./types";
import { ScaleComparison } from "./templates/ScaleComparison";
import { MetricCounter } from "./templates/MetricCounter";
import { TimelineStep } from "./templates/TimelineStep";
import { ProcessFlow } from "./templates/ProcessFlow";
import { LayeredSvgAnimator } from "./templates/LayeredSvgAnimator";

export const SceneRouter: React.FC<MotionDiagramProps> = (props) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const canvasFormat = props.canvasFormat === "portrait" ? "portrait" : "landscape";

  const fadeFrames = Math.max(4, Math.round(0.2 * fps));
  const opacity = interpolate(frame, [0, fadeFrames], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.cubic),
  });

  const renderTemplate = () => {
    switch (props.template) {
      case "scale_comparison":
        return (
          <ScaleComparison
            data={props.data as ScaleComparisonData}
            canvasFormat={canvasFormat}
          />
        );
      case "metric_counter":
        return (
          <MetricCounter
            data={props.data as MetricCounterData}
            canvasFormat={canvasFormat}
          />
        );
      case "timeline_step":
        return (
          <TimelineStep
            data={props.data as TimelineStepData}
            canvasFormat={canvasFormat}
          />
        );
      case "process_flow":
        return (
          <ProcessFlow
            data={props.data as ProcessFlowData}
            canvasFormat={canvasFormat}
          />
        );
      case "layered_svg":
        return (
          <LayeredSvgAnimator
            data={props.data as LayeredSvgData}
            canvasFormat={canvasFormat}
          />
        );
      default:
        return (
          <div
            style={{
              padding: 36,
              backgroundColor: THEME.surface,
              border: `1px solid ${THEME.grid}`,
              borderRadius: 8,
              color: THEME.muted,
              fontFamily: THEME.fontMono,
              fontSize: 22,
            }}
          >
            Unsupported diagram template: {String(props.template)}
          </div>
        );
    }
  };

  return (
    <BlueprintCanvas canvasFormat={canvasFormat}>
      <div
        style={{
          width: "100%",
          height: "100%",
          display: "flex",
          flexDirection: "column",
          justifyContent: "center",
          opacity,
        }}
      >
        {renderTemplate()}
      </div>
    </BlueprintCanvas>
  );
};
