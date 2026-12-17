import TrainMultiSegment from './TrainMultiSegment';
import HotelMultiSegment from '../hotel-multi-segment/HotelMultiSegment';
import FlightMultiSegment from '../flight-multi-segment/FlightMultiSegment';
import DrivingMultiSegment from '../driving-multi-segment/DrivingMultiSegment';

import { HOTEL_MULTI_SEGMENT_SKILL, TRAIN_MULTI_SEGMENT_SKILL } from './types';
import { FLIGHT_MULTI_SEGMENT_SKILL } from '../flight-multi-segment/types';
import { DRIVING_MULTI_SEGMENT_SKILL } from '../driving-multi-segment/types';

export interface UiSkillProps<TData, TPayload> {
  data: TData;
  onSubmit: (payload: TPayload) => void;
  submitting?: boolean;
  submitted?: boolean;
  initialSelections?: Record<string, string>;
}

export type RegisteredSkillComponent =
  (typeof UI_SKILL_REGISTRY)[keyof typeof UI_SKILL_REGISTRY];

export const UI_SKILL_REGISTRY = {
  [TRAIN_MULTI_SEGMENT_SKILL]: TrainMultiSegment,
  [HOTEL_MULTI_SEGMENT_SKILL]: HotelMultiSegment,
  [FLIGHT_MULTI_SEGMENT_SKILL]: FlightMultiSegment,
  [DRIVING_MULTI_SEGMENT_SKILL]: DrivingMultiSegment,
} as const;