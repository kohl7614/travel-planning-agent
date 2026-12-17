

export const TRAIN_MULTI_SEGMENT_SKILL = 'train_multi_segment' as const;

export type TrainMultiSegmentSkillName = typeof TRAIN_MULTI_SEGMENT_SKILL;


export interface TrainOption {
  trainNo: string;
  startTime: string;
  endTime: string;
  startStation: string;
  endStation: string;
  duration: string;
  price: number;
  seatType: string;
  ticketStatus: string;
  option_id: string;
}

export interface TrainSegment {
  segment_id: string;
  from: string;
  to: string;
  date: string;
  train_list: TrainOption[];
}

export interface TrainMultiSegmentSkillData {
  skill_name: TrainMultiSegmentSkillName;
  segments: TrainSegment[];
}


export type TrainStage = 'select' | 'preview' | 'submit';

export type TrainSelectionMap = Record<string, string>;

export interface TrainMultiSegmentSubmitPayload {
  skill_name: TrainMultiSegmentSkillName;
  segments: Array<{ segment_id: string; option_id: string; trainNo: string }>;
}

export interface TrainSubmitResult {
  ok: boolean;
  code: string;
  msg: string;
  accepted: Array<{ segment_id: string; option_id: string; trainNo: string }>;
  texts?: string[];
}


export const TRAIN_SKILL_INPUT_SCHEMA = {
  type: 'object',
  required: ['legs'],
  properties: {
    legs: {
      type: 'array',
      minItems: 1,
      description: '按顺序排列的行程段（闭环时最后一段回到起点），长度即段数',
      items: {
        type: 'object',
        required: ['from', 'to', 'travel_date'],
        properties: {
          from: { type: 'string', description: '该段出发城市，如 石家庄' },
          to: { type: 'string', description: '该段到达城市，如 北京' },
          travel_date: {
            type: 'string',
            description: '该段乘车日期 YYYY-MM-DD（后端同时兼容 date 字段名）',
          },
        },
      },
    },
    seat_type: {
      type: 'string',
      description: '可选，期望席别（二等座 / 一等座 / 商务座），默认二等座',
    },
    max_options_per_leg: {
      type: 'integer',
      minimum: 1,
      maximum: 30,
      description: '可选，每段返回的车次上限，默认 5',
    },
  },
} as const;

export const TRAIN_SKILL_OUTPUT_SCHEMA = {
  type: 'object',
  required: ['skill_name', 'segments'],
  properties: {
    skill_name: {
      type: 'string',
      const: TRAIN_MULTI_SEGMENT_SKILL,
      description: 'UI Skill 注册键，前端据此匹配渲染组件',
    },
    segments: {
      type: 'array',
      minItems: 1,
      description: '全部行程段，顺序与入参 legs 一致（并行查询后统一组装），长度即段数',
      items: {
        type: 'object',
        required: ['segment_id', 'from', 'to', 'date', 'train_list'],
        properties: {
          segment_id: { type: 'string', description: '段唯一标识，如 s1 / s2 / s3' },
          from: { type: 'string', description: '该段出发城市' },
          to: { type: 'string', description: '该段到达城市' },
          date: { type: 'string', description: '该段乘车日期 YYYY-MM-DD' },
          train_list: {
            type: 'array',
            description: '该段可选车次（后端已按发车时间升序）；为空表示该段未查到班次',
            items: {
              type: 'object',
              required: [
                'option_id',
                'trainNo',
                'startTime',
                'endTime',
                'startStation',
                'endStation',
                'duration',
                'price',
                'seatType',
                'ticketStatus',
              ],
              properties: {
                option_id: {
                  type: 'string',
                  description:
                    '段内唯一标识：车次-发车时刻-到达站（同车次号可能有多趟，故身份以本字段为准）',
                },
                trainNo: { type: 'string', description: '车次号，如 D40 / G547 / G1952' },
                startTime: { type: 'string', description: '发车时刻 HH:mm' },
                endTime: { type: 'string', description: '到达时刻 HH:mm' },
                startStation: { type: 'string', description: '出发站中文名' },
                endStation: { type: 'string', description: '到达站中文名' },
                duration: { type: 'string', description: '历时 HH:mm' },
                price: { type: 'number', description: '票价（元/人）' },
                seatType: { type: 'string', description: '座位类型' },
                ticketStatus: { type: 'string', description: '余票状态：有票 / 无票 / 候补 / N张' },
              },
            },
          },
        },
      },
    },
  },
} as const;

export const TRAIN_SKILL_SUBMIT_SCHEMA = {
  request: {
    type: 'object',
    required: ['skill_name', 'segments'],
    properties: {
      skill_name: { type: 'string', const: TRAIN_MULTI_SEGMENT_SKILL },
      segments: {
        type: 'array',
        description: '全部段的选中结果，顺序不限（后端按 segment_id 归位）',
        items: {
          type: 'object',
          required: ['segment_id', 'option_id'],
          properties: {
            segment_id: { type: 'string', description: '必须存在于下发 payload 的 segments 中' },
            option_id: {
              type: 'string',
              description: '身份字段，必须存在于该段 train_list 的 option_id 中',
            },
            trainNo: { type: 'string', description: '车次号，随 option_id 回传，仅作展示/日志' },
          },
        },
      },
    },
  },
  response: {
    type: 'object',
    required: ['ok', 'code', 'msg', 'accepted'],
    properties: {
      ok: { type: 'boolean', description: '全部段基础校验通过为 true' },
      code: {
        type: 'string',
        description:
          'OK / EMPTY_SELECTION / SEGMENT_NOT_FOUND / TRAIN_NOT_FOUND / INCOMPLETE / NO_PAYLOAD / INVALID_PAYLOAD',
      },
      msg: { type: 'string', description: '面向用户的中文说明' },
      accepted: {
        type: 'array',
        description: '校验通过的选中项（原样回显）',
        items: {
          type: 'object',
          required: ['segment_id', 'option_id'],
          properties: {
            segment_id: { type: 'string' },
            option_id: { type: 'string' },
            trainNo: { type: 'string' },
          },
        },
      },
    },
  },
} as const;



export const HOTEL_MULTI_SEGMENT_SKILL = 'hotel_multi_segment' as const;

export type HotelMultiSegmentSkillName = typeof HOTEL_MULTI_SEGMENT_SKILL;

export type HotelMode = 'hotel' | 'brand';

export interface HotelOption {
  hotel_id: string;
  hotelName: string;
  totalPrice: number;
  pricePerNight: number;
  starRating: number;
  address: string;
}

export interface HotelBrand {
  brand_id: string;
  brandName: string;
}

export interface HotelSegment {
  segment_id: string;
  city: string;
  checkInDate: string;
  checkOutDate: string;
  guestCount: number;
  priceLevel: string;
  mode: HotelMode;
  hotel_list: HotelOption[];
  brand_list: HotelBrand[];
}

export interface HotelMultiSegmentSkillData {
  skill_name: HotelMultiSegmentSkillName;
  segments: HotelSegment[];
}


export type HotelStage = 'select' | 'preview' | 'submit';

export type HotelSelectionMap = Record<string, string>;

export interface HotelMultiSegmentSubmitPayload {
  skill_name: HotelMultiSegmentSkillName;
  segments: Array<{
    segment_id: string;
    mode: HotelMode;
    hotel_id: string;
    brand_id: string;
  }>;
}

export interface HotelMultiSegmentSubmitResult {
  ok: boolean;
  code: string;
  msg: string;
  accepted: HotelMultiSegmentSubmitPayload['segments'];
  texts?: string[];
}


export const HOTEL_SKILL_INPUT_SCHEMA = {
  type: 'object',
  required: ['segments'],
  properties: {
    segments: {
      type: 'array',
      minItems: 1,
      description: '按行程顺序排列的住宿段（每站一段），长度即段数',
      items: {
        type: 'object',
        required: ['city', 'checkInDate', 'checkOutDate'],
        properties: {
          city: { type: 'string', description: '该段住宿城市，如 石家庄' },
          checkInDate: { type: 'string', description: '入住日期 YYYY-MM-DD' },
          checkOutDate: { type: 'string', description: '离店日期 YYYY-MM-DD' },
          guestCount: { type: 'integer', minimum: 1, description: '入住人数，默认 1' },
          priceLevel: {
            type: 'string',
            description: '房型档位（经济型 / 舒适型 / 星级酒店 / 民宿 / 青年旅社），默认经济型',
          },
        },
      },
    },
    max_options_per_segment: {
      type: 'integer',
      minimum: 1,
      maximum: 20,
      description: '可选，每段向 MCP 请求的门店候选上限，默认 5',
    },
  },
} as const;

export const HOTEL_SKILL_OUTPUT_SCHEMA = {
  type: 'object',
  required: ['skill_name', 'segments'],
  properties: {
    skill_name: {
      type: 'string',
      const: HOTEL_MULTI_SEGMENT_SKILL,
      description: 'UI Skill 注册键，前端据此匹配渲染组件',
    },
    segments: {
      type: 'array',
      minItems: 1,
      description: '全部住宿段，顺序与入参一致（并行查询后统一组装），长度即段数',
      items: {
        type: 'object',
        required: [
          'segment_id',
          'city',
          'checkInDate',
          'checkOutDate',
          'guestCount',
          'priceLevel',
          'mode',
          'hotel_list',
          'brand_list',
        ],
        properties: {
          segment_id: { type: 'string', description: '段唯一标识，如 h1 / h2 / h3' },
          city: { type: 'string', description: '该段住宿城市' },
          checkInDate: { type: 'string', description: '入住日期 YYYY-MM-DD' },
          checkOutDate: { type: 'string', description: '离店日期 YYYY-MM-DD' },
          guestCount: { type: 'integer', description: '入住人数' },
          priceLevel: { type: 'string', description: '房型档位' },
          mode: {
            type: 'string',
            enum: ['hotel', 'brand'],
            description: 'hotel=渲染门店卡片；brand=渲染品牌卡片（实时报价不可用）',
          },
          hotel_list: {
            type: 'array',
            description: '门店候选（mode=brand 时为空数组）',
            items: {
              type: 'object',
              required: [
                'hotel_id',
                'hotelName',
                'totalPrice',
                'pricePerNight',
                'starRating',
                'address',
              ],
              properties: {
                hotel_id: { type: 'string', description: '段内唯一标识，如 h1-1' },
                hotelName: { type: 'string', description: '门店名称' },
                totalPrice: { type: 'number', description: '住宿总价（元）' },
                pricePerNight: { type: 'number', description: '每晚单价（元/晚）' },
                starRating: { type: 'number', description: '评分 / 星级' },
                address: { type: 'string', description: '门店地址' },
              },
            },
          },
          brand_list: {
            type: 'array',
            description: '品牌候选（mode=hotel 时为空数组）',
            items: {
              type: 'object',
              required: ['brand_id', 'brandName'],
              properties: {
                brand_id: { type: 'string', description: '段内唯一标识，如 b2-1' },
                brandName: { type: 'string', description: '品牌名称，如 如家 / 汉庭' },
              },
            },
          },
        },
      },
    },
  },
} as const;

export const HOTEL_SKILL_SUBMIT_SCHEMA = {
  request: {
    type: 'object',
    required: ['skill_name', 'segments'],
    properties: {
      skill_name: { type: 'string', const: HOTEL_MULTI_SEGMENT_SKILL },
      segments: {
        type: 'array',
        description: '全部住宿段的选中结果，顺序不限（后端按 segment_id 归位）',
        items: {
          type: 'object',
          required: ['segment_id', 'mode'],
          properties: {
            segment_id: { type: 'string', description: '必须存在于下发 payload 的 segments 中' },
            mode: {
              type: 'string',
              enum: ['hotel', 'brand'],
              description: '必须与该段下发 payload 的 mode 一致',
            },
            hotel_id: { type: 'string', description: "mode='hotel' 时必填，如 h1-1" },
            brand_id: { type: 'string', description: "mode='brand' 时必填，如 b2-1" },
          },
        },
      },
    },
  },
  response: {
    type: 'object',
    required: ['ok', 'code', 'msg', 'accepted'],
    properties: {
      ok: { type: 'boolean', description: '全部段基础校验通过为 true' },
      code: {
        type: 'string',
        description:
          'OK / NO_PAYLOAD / EMPTY_SELECTION / INVALID_PAYLOAD / SEGMENT_NOT_FOUND / MODE_MISMATCH / MISSING_HOTEL_ID / MISSING_BRAND_ID / HOTEL_NOT_FOUND / BRAND_NOT_FOUND / INCOMPLETE',
      },
      msg: { type: 'string', description: '面向用户的中文说明' },
      accepted: {
        type: 'array',
        description: '校验通过的选中项（原样回显）',
        items: {
          type: 'object',
          required: ['segment_id', 'mode'],
          properties: {
            segment_id: { type: 'string' },
            mode: { type: 'string', enum: ['hotel', 'brand'] },
            hotel_id: { type: 'string' },
            brand_id: { type: 'string' },
          },
        },
      },
      texts: {
        type: 'array',
        description: '已选定各段的展示文本（后端据此拼续跑发言）',
        items: { type: 'string' },
      },
    },
  },
} as const;