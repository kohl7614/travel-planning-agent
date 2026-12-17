

export const DRIVING_MULTI_SEGMENT_SKILL = 'driving_multi_segment' as const;

export type DrivingMultiSegmentSkillName = typeof DRIVING_MULTI_SEGMENT_SKILL;


export interface DrivingSegment {
  segment_id: string;
  from: string;
  to: string;
  date: string;
  ok: boolean;
  distance_km: number;
  duration_text: string;
  tolls: number;
  traffic_lights: number;
  summary: string;
}

export interface DrivingMultiSegmentSkillData {
  skill_name: DrivingMultiSegmentSkillName;
  segments: DrivingSegment[];
}


export type DrivingStage = 'select' | 'preview' | 'submit';

export interface DrivingMultiSegmentSubmitPayload {
  skill_name: DrivingMultiSegmentSkillName;
  segments: Array<{ segment_id: string }>;
}

export interface DrivingSubmitResult {
  ok: boolean;
  code: string;
  msg: string;
  accepted: Array<{ segment_id: string }>;
  texts?: string[];
}