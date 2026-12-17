'use client';


import { useCallback, useState } from 'react';
import { UI_SKILL_REGISTRY } from '@/components/skills/train-multi-segment/skillRegistry';
import type {
  HotelMultiSegmentSkillData,
  HotelMultiSegmentSubmitPayload,
} from '@/components/skills/train-multi-segment/types';

export const MOCK_HOTEL_MULTI_SEGMENT_A: HotelMultiSegmentSkillData = {
  skill_name: 'hotel_multi_segment',
  segments: [
    {
      segment_id: 'h1',
      city: '石家庄',
      checkInDate: '2026-09-20',
      checkOutDate: '2026-09-22',
      guestCount: 1,
      priceLevel: '经济型',
      mode: 'hotel',
      hotel_list: [
        {
          hotel_id: 'h1-1',
          hotelName: '尚客优酒店（石家庄长安区谈固北大街店）',
          totalPrice: 302,
          pricePerNight: 151,
          starRating: 2.0,
          address: '丰收路与金永街交叉口西60米, 长安区, 石家庄',
        },
        {
          hotel_id: 'h1-2',
          hotelName: '汉庭酒店（石家庄北国商城店）',
          totalPrice: 378,
          pricePerNight: 189,
          starRating: 3.0,
          address: '中山东路 289 号, 长安区, 石家庄',
        },
        {
          hotel_id: 'h1-3',
          hotelName: '如家快捷酒店（石家庄火车站店）',
          totalPrice: 336,
          pricePerNight: 168,
          starRating: 2.5,
          address: '站前街 12 号, 桥西区, 石家庄',
        },
      ],
      brand_list: [],
    },
    {
      segment_id: 'h2',
      city: '上海',
      checkInDate: '2026-09-22',
      checkOutDate: '2026-09-24',
      guestCount: 1,
      priceLevel: '经济型',
      mode: 'brand',
      hotel_list: [],
      brand_list: [
        { brand_id: 'h2-1', brandName: '如家快捷酒店' },
        { brand_id: 'h2-2', brandName: '汉庭酒店' },
        { brand_id: 'h2-3', brandName: '7 天连锁酒店' },
        { brand_id: 'h2-4', brandName: '锦江之星' },
        { brand_id: 'h2-5', brandName: '格林豪泰' },
      ],
    },
  ],
};

export const MOCK_HOTEL_MULTI_SEGMENT_B: HotelMultiSegmentSkillData = {
  skill_name: 'hotel_multi_segment',
  segments: [
    {
      segment_id: 'h1',
      city: '北京',
      checkInDate: '2026-09-20',
      checkOutDate: '2026-09-22',
      guestCount: 2,
      priceLevel: '舒适型',
      mode: 'hotel',
      hotel_list: [
        {
          hotel_id: 'h1-1',
          hotelName: '全季酒店（北京国贸店）',
          totalPrice: 916,
          pricePerNight: 458,
          starRating: 4.5,
          address: '建国路 87 号, 朝阳区, 北京',
        },
        {
          hotel_id: 'h1-2',
          hotelName: '桔子水晶酒店（北京三里屯店）',
          totalPrice: 1056,
          pricePerNight: 528,
          starRating: 4.7,
          address: '工体北路 8 号, 朝阳区, 北京',
        },
      ],
      brand_list: [],
    },
    {
      segment_id: 'h2',
      city: '成都',
      checkInDate: '2026-09-22',
      checkOutDate: '2026-09-24',
      guestCount: 2,
      priceLevel: '舒适型',
      mode: 'brand',
      hotel_list: [],
      brand_list: [
        { brand_id: 'h2-1', brandName: '全季酒店' },
        { brand_id: 'h2-2', brandName: '亚朵酒店' },
        { brand_id: 'h2-3', brandName: '维也纳酒店' },
      ],
    },
    {
      segment_id: 'h3',
      city: '西安',
      checkInDate: '2026-09-24',
      checkOutDate: '2026-09-26',
      guestCount: 2,
      priceLevel: '经济型',
      mode: 'hotel',
      hotel_list: [
        {
          hotel_id: 'h3-1',
          hotelName: '汉庭酒店（西安钟楼店）',
          totalPrice: 396,
          pricePerNight: 198,
          starRating: 3.0,
          address: '北大街 108 号, 碑林区, 西安',
        },
        {
          hotel_id: 'h3-2',
          hotelName: '如家精选酒店（西安大雁塔店）',
          totalPrice: 436,
          pricePerNight: 218,
          starRating: 3.2,
          address: '雁塔路 27 号, 雁塔区, 西安',
        },
      ],
      brand_list: [],
    },
  ],
};

const MOCKS: Array<{ label: string; hint: string; data: HotelMultiSegmentSkillData }> = [
  { label: '样例 A · 2 段', hint: '石家庄门店 → 上海品牌', data: MOCK_HOTEL_MULTI_SEGMENT_A },
  { label: '样例 B · 3 段', hint: '北京门店 → 成都品牌 → 西安门店', data: MOCK_HOTEL_MULTI_SEGMENT_B },
];

export default function HotelMultiSegmentPreviewPage() {
  const [mockIndex, setMockIndex] = useState(0);
  const [submitted, setSubmitted] = useState<HotelMultiSegmentSubmitPayload | null>(null);

  const skillData = MOCKS[mockIndex].data;

  const SkillComponent = UI_SKILL_REGISTRY[skillData.skill_name];

  const handleSubmit = useCallback((payload: HotelMultiSegmentSubmitPayload) => {
    setSubmitted(payload);
  }, []);

  return (
    <div className="h-screen overflow-y-auto bg-sand p-6">
      <div className="mx-auto flex max-w-[760px] flex-col gap-5">
        <header className="text-center">
          <h1 className="font-serif text-2xl text-text-serif">
            UI Skill 预览 · hotel_multi_segment
          </h1>
          <p className="mt-1 text-xs text-text-light">
            段数由后端 payload 决定（前端不写死）：N 段自动生成 N 步选择 + 1 步预览；
            同一 payload 内可混合门店 / 品牌两种模式
          </p>
          {}
          <div className="mt-3 flex items-center justify-center gap-2">
            {MOCKS.map((mock, index) => (
              <button
                key={mock.label}
                type="button"
                onClick={() => {
                  setMockIndex(index);
                  setSubmitted(null);
                }}
                className={`rounded-full border px-4 py-1 text-xs transition-colors duration-200 ${
                  mockIndex === index
                    ? 'border-primary bg-primary text-white'
                    : 'border-black/15 bg-white/70 text-text-main hover:border-primary/50'
                }`}
              >
                {mock.label}
                <span className="ml-1 opacity-70">{mock.hint}</span>
              </button>
            ))}
          </div>
        </header>

        {}
        <SkillComponent
          key={`${mockIndex}-${skillData.segments.length}`}
          data={skillData}
          onSubmit={handleSubmit}
        />

        {}
        {submitted && (
          <section className="rounded-lg border border-primary/20 bg-white/70 p-4">
            <h2 className="mb-2 text-sm font-semibold text-text-serif">
              onSubmit 收到的提交数据（交后端 submit 工具，仅基础校验、不校验日期）
            </h2>
            <pre className="thin-scroll overflow-x-auto rounded-sm bg-sand p-3 text-xs text-text-main">
              {JSON.stringify(submitted, null, 2)}
            </pre>
          </section>
        )}
      </div>
    </div>
  );
}