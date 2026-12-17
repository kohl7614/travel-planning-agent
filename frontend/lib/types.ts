
export interface User {
  id?: string | number;
  username?: string;
  email?: string;
  [key: string]: unknown;
}

export interface AuthResponse {
  access_token: string;
  user: User;
}

export interface Conversation {
  id: string;
  title: string;
  updated_at?: string;
  created_at?: string;
}

export type MessageRole = 'user' | 'assistant';

export type MessageKind = 'normal' | 'loading';

export interface ChatMessage {
  id: string;
  role: MessageRole;
  content: string;
  kind: MessageKind;
  planId?: string;
  planPending?: boolean;
  skillUi?: SkillUiFrame;
  waiting?: boolean;
  createdAt: number;
}

export type StreamEventRole =
  | 'assistant'
  | 'assistant_reset'
  | 'skills'
  | 'skill_ui'
  | 'itinerary_plans'
  | 'done'
  | 'error'
  | 'end';

export interface StreamEvent {
  role: StreamEventRole;
  content?: unknown;
  code?: number;
}

export interface SkillEvent {
  skill_name: string;
  title: string;
  desc: string;
}

export interface SkillUiFrame {
  skill_name: string;
  data: unknown;
  submitted?: { selections?: Record<string, string> };
}

export interface ItineraryPlanEvent {
  status: 'pending' | 'success' | 'error';
  id: string;
  message: string;
}


export interface ScenicSpot {
  toponym: string;
  toponym_desc: string;
  toponym_image: string;
  toponym_image_list: string[];
  longitude?: number | null;
  latitude?: number | null;
}

export interface ItineraryItem {
  time: string;
  scenic_spots_list: ScenicSpot[];
}

export interface ItineraryDay {
  id: string;
  day: string;
  itinerary: ItineraryItem[];
  route_polylines?: number[][];
}

export interface TravelItinerary {
  title: string;
  itinerary_list: ItineraryDay[];
}

export interface HistoryMessage {
  role: 'user' | 'assistant';
  content: string;
  extra_info?: {
    original?: string;
    itinerary_plans?: ItineraryPlanEvent;
    skill_ui?: SkillUiFrame;
    [key: string]: unknown;
  };
}

export interface ApiErrorBody {
  detail?: string;
  message?: string;
  [key: string]: unknown;
}

export interface TripFormPayload {
  departure_city: string;
  departure_date: string;
  travel_days: number;
  destination: string;
  adult_count: number;
  children_count: number;
  budget_min: number;
  budget_max: number;
  transport_types: Array<'train' | 'flight' | 'driving'>;
  travel_styles: Array<'relaxation' | 'culture' | 'adventure' | 'food'>;
  food_preferences: Array<'specialty' | 'chain' | 'local'>;
  accommodation_types: Array<'star_hotel' | 'economy_hotel' | 'hostel' | 'youth_hostel'>;
  special_needs: string;
  auto_confirm: boolean;
}

export interface SendMessageArg {
  content: string;
  form?: TripFormPayload;
}
