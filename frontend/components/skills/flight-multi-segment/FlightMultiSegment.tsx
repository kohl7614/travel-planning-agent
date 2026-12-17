'use client';


import { memo, useCallback, useMemo, useState } from 'react';
import {
  FLIGHT_MULTI_SEGMENT_SKILL,
  type FlightMultiSegmentSkillData,
  type FlightMultiSegmentSubmitPayload,
  type FlightOption,
  type FlightSegment,
  type FlightSelectionMap,
  type FlightStage,
} from './types';

export { FLIGHT_MULTI_SEGMENT_SKILL };

export interface FlightMultiSegmentProps {
  data: FlightMultiSegmentSkillData;
  onSubmit: (payload: FlightMultiSegmentSubmitPayload) => void;
  submitting?: boolean;
  submitted?: boolean;
  initialSelections?: Record<string, string>;
}


function findFlight(segment: FlightSegment, optionId?: string): FlightOption | undefined {
  if (!optionId) return undefined;
  return segment.flight_list.find((item) => item.option_id === optionId);
}

function priceText(price: number): string {
  return price > 0 ? `¥${price}` : '价格待定';
}


function SkillProgress({
  segments,
  activeIndex,
}: {
  segments: FlightSegment[];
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


interface FlightCardProps {
  flight: FlightOption;
  selected: boolean;
  onPick: (optionId: string) => void;
}

function FlightCard({ flight, selected, onPick }: FlightCardProps) {
  return (
    <button
      type="button"
      onClick={() => onPick(flight.option_id)}
      aria-pressed={selected}
      className={`w-full rounded-md border p-4 text-left transition-all duration-200 ${
        selected
          ? 'border-primary bg-primary/5 shadow-icon'
          : 'border-black/10 bg-white/70 hover:border-primary/50 hover:bg-white'
      }`}
    >
      {}
      <div className="mb-2 flex items-center justify-between gap-2">
        <span className="font-serif text-lg font-bold text-text-serif">
          {flight.flight_no}
          {selected && <i className="fa-solid fa-circle-check ml-2 text-sm text-primary" />}
        </span>
        <span className="text-xs font-semibold text-accent">{priceText(flight.price)}</span>
      </div>

      {}
      <div className="flex items-center gap-3 text-sm text-text-main">
        <span className="shrink-0 text-right">
          <span className="block font-semibold">{flight.dep_time}</span>
          <span className="block text-[11px] text-text-light">{flight.dep_airport}</span>
        </span>
        <span className="flex min-w-0 flex-1 flex-col items-center">
          <span className="text-[11px] text-text-light">{flight.duration || '—'}</span>
          <span className="flex w-full items-center gap-1 text-text-light/60">
            <span className="h-px flex-1 bg-current" />
            <i className="fa-solid fa-plane text-[10px]" />
            <span className="h-px flex-1 bg-current" />
          </span>
        </span>
        <span className="shrink-0">
          <span className="block font-semibold">{flight.arr_time}</span>
          <span className="block text-[11px] text-text-light">{flight.arr_airport}</span>
        </span>
      </div>
    </button>
  );
}


function FlightMultiSegment({
  data,
  onSubmit,
  submitting = false,
  submitted = false,
  initialSelections,
}: FlightMultiSegmentProps) {
  const segments = data.segments;

  const [stage, setStage] = useState<FlightStage>(submitted ? 'submit' : 'select');
  const [stepIndex, setStepIndex] = useState(0);
  const [selections, setSelections] = useState<FlightSelectionMap>(initialSelections ?? {});

  const isPreview = stage === 'preview' || stage === 'submit';
  const isLastStep = stepIndex >= segments.length - 1;
  const currentSegment = segments[stepIndex];
  const currentSelection = currentSegment
    ? selections[currentSegment.segment_id]
    : undefined;
  const currentEmpty = Boolean(currentSegment) && currentSegment.flight_list.length === 0;
  const nextDisabled =
    Boolean(currentSegment) && currentSegment.flight_list.length > 0 && !currentSelection;

  const allPickableSelected = segments.every(
    (segment) =>
      segment.flight_list.length === 0 || Boolean(selections[segment.segment_id]),
  );
  const canSubmit = allPickableSelected && !submitting && stage !== 'submit' && !submitted;

  const handlePick = useCallback((segmentId: string, optionId: string) => {
    setSelections((prev) => ({ ...prev, [segmentId]: optionId }));
  }, []);

  const handleNext = useCallback(() => {
    if (!currentEmpty && !currentSelection) return;
    if (isLastStep) {
      setStage('preview');
      return;
    }
    setStepIndex((prev) => Math.min(prev + 1, segments.length - 1));
  }, [currentEmpty, currentSelection, isLastStep, segments.length]);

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
      skill_name: FLIGHT_MULTI_SEGMENT_SKILL,
      segments: segments.flatMap((segment) => {
        const optionId = selections[segment.segment_id];
        if (!optionId) return [];
        return [
          {
            segment_id: segment.segment_id,
            option_id: optionId,
            flight_no: findFlight(segment, optionId)?.flight_no ?? '',
          },
        ];
      }),
    });
  }, [canSubmit, onSubmit, segments, selections]);

  const pickedTotal = useMemo(
    () =>
      segments.reduce(
        (sum, segment) =>
          sum + (findFlight(segment, selections[segment.segment_id])?.price ?? 0),
        0,
      ),
    [segments, selections],
  );

  return (
    <section className="glass-card w-full rounded-lg bg-white/85 p-6">
      {}
      <header className="mb-4 flex items-start justify-between gap-3">
        <div>
          <h3 className="font-serif text-xl text-text-serif">
            <i className="fa-solid fa-plane mr-2 text-accent" />
            多段航班行程
          </h3>
          <p className="mt-1 text-xs text-text-light">
            共 {segments.length} 段 · 分 {segments.length + 1} 步完成选择 ·
            后端已一次性并行查询全部段航班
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
      {!isPreview && (
        <div>
          <div className="mb-3 flex flex-wrap items-center gap-2 text-sm">
            <span className="rounded-full bg-accent/10 px-3 py-0.5 text-xs font-semibold text-accent">
              Step {stepIndex + 1} / {segments.length}
            </span>
            <span className="font-semibold text-text-serif">
              {currentSegment.from} → {currentSegment.to}
            </span>
            <span className="text-xs text-text-light">{currentSegment.date}</span>
          </div>
          <div className="flex flex-col gap-3">
            {currentEmpty ? (
              <p className="rounded-md border border-amber-200 bg-amber-50 px-4 py-3 text-xs text-amber-700">
                该日期暂无航班数据，可调整出发日期或改选其他交通方式
              </p>
            ) : (
              currentSegment.flight_list.map((flight) => (
                <FlightCard
                  key={flight.option_id}
                  flight={flight}
                  selected={currentSelection === flight.option_id}
                  onPick={(optionId) => handlePick(currentSegment.segment_id, optionId)}
                />
              ))
            )}
          </div>
        </div>
      )}

      {}
      {isPreview && (
        <div className="flex flex-col gap-3">
          {segments.map((segment, index) => {
            const flight = findFlight(segment, selections[segment.segment_id]);
            return (
              <div
                key={segment.segment_id}
                className="rounded-md border border-black/10 bg-white/70 p-4"
              >
                <div className="mb-2 flex items-center justify-between">
                  <span className="text-sm font-semibold text-text-serif">
                    第 {index + 1} 段 · {segment.from} → {segment.to}
                  </span>
                  <span className="text-xs text-text-light">{segment.date}</span>
                </div>
                {flight ? (
                  <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-sm text-text-main">
                    <span className="font-serif font-bold text-text-serif">
                      {flight.flight_no}
                    </span>
                    <span>
                      {flight.dep_airport} {flight.dep_time} → {flight.arr_airport}{' '}
                      {flight.arr_time}
                    </span>
                    <span className="text-xs text-text-light">
                      历时 {flight.duration || '—'}
                    </span>
                    <span className="ml-auto text-xs font-semibold text-accent">
                      {priceText(flight.price)}
                    </span>
                  </div>
                ) : segment.flight_list.length === 0 ? (
                  <p className="text-xs text-text-light">未查询到航班，未选择</p>
                ) : (
                  <p className="text-xs text-red-500">
                    该段尚未选择航班，请返回上一步补选
                  </p>
                )}
              </div>
            );
          })}

          {}
          <div className="flex items-center justify-between rounded-md bg-primary/5 px-4 py-3 text-sm">
            <span className="text-text-serif">合计票价（单人）</span>
            <span className="font-semibold text-accent">{priceText(pickedTotal)}</span>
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
            disabled={nextDisabled}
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

export default memo(FlightMultiSegment);