'use client';


import { memo, useCallback, useMemo, useState } from 'react';
import {
  DRIVING_MULTI_SEGMENT_SKILL,
  type DrivingMultiSegmentSkillData,
  type DrivingMultiSegmentSubmitPayload,
  type DrivingSegment,
  type DrivingStage,
} from './types';

export { DRIVING_MULTI_SEGMENT_SKILL };

export interface DrivingMultiSegmentProps {
  data: DrivingMultiSegmentSkillData;
  onSubmit: (payload: DrivingMultiSegmentSubmitPayload) => void;
  submitting?: boolean;
  submitted?: boolean;
  initialSelections?: Record<string, string>;
}


function distanceText(km: number): string {
  return km > 0 ? `${km} km` : '距离未知';
}

function durationText(text: string): string {
  return text || '—';
}

function tollsText(tolls: number): string {
  return tolls > 0 ? `¥${tolls}` : '免费/未知';
}

const NOT_READY_REASON =
  '该段实时自驾路线暂时查询不到（城市未收录坐标或高德未返回结果），请返回上一步或稍后在对话中重新查询。';


function SkillProgress({
  segments,
  activeIndex,
}: {
  segments: DrivingSegment[];
  activeIndex: number;
}) {
  const nodes = useMemo(
    () => [
      ...segments.map((segment, index) => ({
        key: segment.segment_id,
        label: `第 ${index + 1} 段`,
        sub: `${segment.from}→${segment.to}`,
      })),
      { key: 'preview', label: '预览确认', sub: '提交前最终核对' },
    ],
    [segments],
  );

  return (
    <ol className="mb-5 flex items-center gap-1">
      {nodes.map((node, index) => {
        const done = index < activeIndex;
        const active = index === activeIndex;
        return (
          <li key={node.key} className="flex min-w-0 flex-1 items-center gap-1">
            <div className="flex min-w-0 flex-col items-center gap-1">
              <span
                className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-full border text-xs font-semibold transition-colors ${
                  done
                    ? 'border-primary bg-primary text-white'
                    : active
                      ? 'border-accent bg-accent/15 text-accent'
                      : 'border-black/10 bg-white/70 text-text-light'
                }`}
              >
                {done ? <i className="fa-solid fa-check" /> : index + 1}
              </span>
              <span
                className={`truncate text-[11px] ${
                  active ? 'font-semibold text-accent' : 'text-text-light'
                }`}
              >
                {node.label}
              </span>
              <span className="truncate text-[10px] text-text-light/80">{node.sub}</span>
            </div>
            {index < nodes.length - 1 && (
              <span
                className={`mb-7 h-px flex-1 ${done ? 'bg-primary/40' : 'bg-black/10'}`}
              />
            )}
          </li>
        );
      })}
    </ol>
  );
}


function RouteCard({ segment }: { segment: DrivingSegment }) {
  return (
    <div className="rounded-md border border-black/10 bg-white/70 p-4">
      {}
      <div className="mb-2 flex items-center justify-between gap-2">
        <span className="font-serif text-lg font-bold text-text-serif">
          <i className="fa-solid fa-car mr-2 text-sm text-accent" />
          {distanceText(segment.distance_km)}
        </span>
        <span className="text-xs font-semibold text-accent">
          预计 {durationText(segment.duration_text)}
        </span>
      </div>

      {}
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-text-light">
        <span>
          <i className="fa-solid fa-money-bill-wave mr-1" />
          过路费 {tollsText(segment.tolls)}
        </span>
        {segment.traffic_lights > 0 && (
          <span>
            <i className="fa-solid fa-traffic-light mr-1" />
            红绿灯 {segment.traffic_lights} 个
          </span>
        )}
        <span className="ml-auto rounded-full bg-primary/10 px-2 py-0.5 text-[10px] text-primary">
          高德默认策略最优路线
        </span>
      </div>

      {}
      {segment.summary && (
        <p className="mt-2 border-t border-black/5 pt-2 text-xs text-text-main">
          <span className="text-text-light">途经：</span>
          {segment.summary}
        </p>
      )}
    </div>
  );
}


function DrivingMultiSegment({
  data,
  onSubmit,
  submitting = false,
  submitted = false,
}: DrivingMultiSegmentProps) {
  const segments = data.segments;

  const [stage, setStage] = useState<DrivingStage>(submitted ? 'submit' : 'select');
  const [stepIndex, setStepIndex] = useState(0);

  const isPreview = stage === 'preview' || stage === 'submit';
  const isLastStep = stepIndex >= segments.length - 1;
  const currentSegment = segments[stepIndex];
  const currentNotReady = Boolean(currentSegment) && !currentSegment.ok;

  const allReady = segments.length > 0 && segments.every((segment) => segment.ok);
  const canSubmit = allReady && !submitting && stage !== 'submit' && !submitted;

  const handleNext = useCallback(() => {
    if (!currentSegment?.ok) return;
    if (isLastStep) {
      setStage('preview');
      return;
    }
    setStepIndex((prev) => Math.min(prev + 1, segments.length - 1));
  }, [currentSegment, isLastStep, segments.length]);

  const handlePrev = useCallback(() => {
    if (isPreview) {
      setStage('select');
      return;
    }
    setStepIndex((prev) => Math.max(0, prev - 1));
  }, [isPreview]);

  const handleSubmit = useCallback(() => {
    if (!canSubmit) return;
    setStage('submit');
    onSubmit({
      skill_name: DRIVING_MULTI_SEGMENT_SKILL,
      segments: segments.map((segment) => ({ segment_id: segment.segment_id })),
    });
  }, [canSubmit, onSubmit, segments]);

  const totals = useMemo(
    () =>
      segments.reduce(
        (acc, segment) => ({
          km: acc.km + (segment.distance_km > 0 ? segment.distance_km : 0),
          tolls: acc.tolls + (segment.tolls > 0 ? segment.tolls : 0),
        }),
        { km: 0, tolls: 0 },
      ),
    [segments],
  );

  return (
    <section className="glass-card w-full rounded-lg bg-white/85 p-6">
      {}
      <header className="mb-4 flex items-start justify-between gap-3">
        <div>
          <h3 className="font-serif text-xl text-text-serif">
            <i className="fa-solid fa-car-side mr-2 text-accent" />
            多段自驾行程
          </h3>
          <p className="mt-1 text-xs text-text-light">
            共 {segments.length} 段 · 分 {segments.length + 1} 步完成确认 ·
            后端已一次性并行查询全部段路线（每段默认策略最优路线，不可选策略）
          </p>
        </div>
        <span className="shrink-0 rounded-full bg-primary/10 px-3 py-1 text-[11px] text-primary">
          {data.skill_name}
        </span>
      </header>

      {}
      <SkillProgress
        segments={segments}
        activeIndex={isPreview ? segments.length : stepIndex}
      />

      {}
      {!isPreview && currentSegment && (
        <div>
          <div className="mb-3 flex flex-wrap items-center gap-2 text-sm">
            <span className="rounded-full bg-accent/10 px-3 py-0.5 text-xs font-semibold text-accent">
              Step {stepIndex + 1} / {segments.length}
            </span>
            <span className="font-semibold text-text-serif">
              {currentSegment.from} → {currentSegment.to}
            </span>
            {currentSegment.date && (
              <span className="text-xs text-text-light">{currentSegment.date}</span>
            )}
          </div>
          {currentNotReady ? (
            <p className="rounded-md border border-amber-200 bg-amber-50 px-4 py-3 text-xs text-amber-700">
              {NOT_READY_REASON}
            </p>
          ) : (
            <RouteCard segment={currentSegment} />
          )}
        </div>
      )}

      {}
      {isPreview && (
        <div className="flex flex-col gap-3">
          {segments.map((segment, index) => (
            <div
              key={segment.segment_id}
              className="rounded-md border border-black/10 bg-white/70 p-4"
            >
              <div className="mb-2 flex items-center justify-between">
                <span className="text-sm font-semibold text-text-serif">
                  第 {index + 1} 段 · {segment.from} → {segment.to}
                </span>
                {segment.date && (
                  <span className="text-xs text-text-light">{segment.date}</span>
                )}
              </div>
              {segment.ok ? (
                <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-sm text-text-main">
                  <span className="font-serif font-bold text-text-serif">
                    {distanceText(segment.distance_km)}
                  </span>
                  <span>预计 {durationText(segment.duration_text)}</span>
                  <span className="text-xs text-text-light">
                    过路费 {tollsText(segment.tolls)}
                  </span>
                  {segment.traffic_lights > 0 && (
                    <span className="text-xs text-text-light">
                      红绿灯 {segment.traffic_lights} 个
                    </span>
                  )}
                </div>
              ) : (
                <p className="text-xs text-red-500">
                  该段实时路线未查询到，请返回上一步查看原因
                </p>
              )}
            </div>
          ))}

          {}
          <div className="flex items-center justify-between rounded-md bg-primary/5 px-4 py-3 text-sm">
            <span className="text-text-serif">合计（里程 / 过路费）</span>
            <span className="font-semibold text-accent">
              {totals.km > 0 ? `${Math.round(totals.km * 10) / 10} km` : '距离未知'} ·{' '}
              {tollsText(totals.tolls)}
            </span>
          </div>
        </div>
      )}

      {}
      <footer className="mt-6 flex items-center justify-between gap-3 border-t border-black/5 pt-4">
        <button
          type="button"
          onClick={handlePrev}
          disabled={submitting || submitted || (!isPreview && stepIndex <= 0)}
          className="rounded-sm border border-black/15 px-5 py-2 text-sm text-text-main transition-colors duration-200 hover:border-primary hover:text-primary disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:border-black/15 disabled:hover:text-text-main"
        >
          <i className="fa-solid fa-chevron-left mr-1.5" />
          上一步
        </button>

        {isPreview ? (
          <button
            type="button"
            onClick={handleSubmit}
            disabled={!canSubmit}
            className="rounded-sm bg-accent px-6 py-2 text-sm font-semibold text-white transition-colors duration-200 hover:bg-accent-hover disabled:cursor-not-allowed disabled:bg-[#ccc]"
          >
            {stage === 'submit' ? (
              <>
                <i className="fa-solid fa-check mr-1.5" /> 已提交
              </>
            ) : submitting ? (
              <>
                <i className="fa-solid fa-spinner fa-spin mr-1.5" /> 提交中...
              </>
            ) : (
              <>
                <i className="fa-solid fa-paper-plane mr-1.5" /> 提交确认
              </>
            )}
          </button>
        ) : (
          <button
            type="button"
            onClick={handleNext}
            disabled={!currentSegment?.ok}
            className="rounded-sm bg-primary px-6 py-2 text-sm font-semibold text-white transition-colors duration-200 hover:bg-primary-light disabled:cursor-not-allowed disabled:bg-[#ccc]"
          >
            {isLastStep ? '预览全部行程' : '下一步'}
            <i className="fa-solid fa-chevron-right ml-1.5" />
          </button>
        )}
      </footer>
    </section>
  );
}

export default memo(DrivingMultiSegment);