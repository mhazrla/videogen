export type CanvasFormat = "landscape" | "portrait";

export type TemplateName =
  | "scale_comparison"
  | "metric_counter"
  | "timeline_step"
  | "process_flow"
  | "layered_svg";

export interface ScaleComparisonItem {
  label: string;
  value: number;
  unit?: string;
  highlight?: boolean;
}

export interface ScaleComparisonData {
  title: string;
  subtitle?: string;
  items: ScaleComparisonItem[];
}

export interface MetricCounterBar {
  label: string;
  value: number;
  highlight?: boolean;
}

export interface MetricCounterData {
  title?: string;
  from: number;
  to: number;
  prefix?: string;
  suffix?: string;
  label: string;
  decimals?: number;
  secondaryLabel?: string;
  secondaryValue?: string;
  deltaText?: string;
  bars?: MetricCounterBar[];
}

export interface TimelineStepItem {
  year: string;
  title: string;
  detail?: string;
  active?: boolean;
}

export interface TimelineStepData {
  title?: string;
  subtitle?: string;
  steps: TimelineStepItem[];
}

export interface ProcessFlowNode {
  title: string;
  sublabel?: string;
  accent?: boolean;
}

export interface ProcessFlowData {
  title?: string;
  subtitle?: string;
  nodes: ProcessFlowNode[];
}

export type SvgAnimationProperty =
  | "translateX"
  | "translateY"
  | "rotate"
  | "scale"
  | "opacity"
  | "strokeDraw"
  | "clipRevealUp";

export type SvgEasingKind = "linear" | "cubicOut" | "cubicInOut";

export interface SvgAnimationTrack {
  targetId: string;
  property: SvgAnimationProperty;
  from: number;
  to: number;
  startPct: number;
  endPct: number;
  easing?: SvgEasingKind;
}

export interface LayeredSvgData {
  title?: string;
  caption?: string;
  svgMarkup: string;
  tracks: SvgAnimationTrack[];
}

export interface MotionDiagramProps {
  [key: string]: unknown;
  template: TemplateName;
  canvasFormat: CanvasFormat;
  durationSec: number;
  fps: number;
  data:
    | ScaleComparisonData
    | MetricCounterData
    | TimelineStepData
    | ProcessFlowData
    | LayeredSvgData
    | Record<string, unknown>;
}
