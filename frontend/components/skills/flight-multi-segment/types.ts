

export const FLIGHT_MULTI_SEGMENT_SKILL = 'flight_multi_segment' as const;

export type FlightMultiSegmentSkillName = typeof FLIGHT_MULTI_SEGMENT_SKILL;


export interface FlightOption {
  flight_no: string;
  dep_time: string;
  arr_time: string;
  dep_airport: string;
  arr_airport: string;
  price: number;
  duration: string;
  option_id: string;
}

export interface FlightSegment {
  segment_id: string;
  from: string;
  to: string;
  date: string;
  flight_list: FlightOption[];
}

export interface FlightMultiSegmentSkillData {
  skill_name: FlightMultiSegmentSkillName;
  segments: FlightSegment[];
}


export type FlightStage = 'select' | 'preview' | 'submit';

export type FlightSelectionMap = Record<string, string>;

export interface FlightMultiSegmentSubmitPayload {
  skill_name: FlightMultiSegmentSkillName;
  segments: Array<{ segment_id: string; option_id: string; flight_no: string }>;
}

export interface FlightSubmitResult {
  ok: boolean;
  code: string;
  msg: string;
  accepted: Array<{ segment_id: string; option_id: string; flight_no: string }>;
  texts?: string[];
}