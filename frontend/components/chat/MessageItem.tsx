'use client';

import { memo, useEffect, useRef, useCallback, useState } from 'react';
import { useDispatch } from 'react-redux';
import type { AppDispatch } from '@/store';
import type { ChatMessage, SkillUiFrame } from '@/lib/types';
import { escapeHtml } from '@/lib/utils';
import {
  fetchPlanThunk,
  streamingTargets,
  submitTrainSkillThunk,
} from '@/store/slices/chatSlice';
import { showToast } from '@/store/slices/uiSlice';
import { UI_SKILL_REGISTRY, type UiSkillProps } from '../skills/train-multi-segment/skillRegistry';
import type { TrainMultiSegmentSkillData } from '../skills/train-multi-segment/types';
import LoadingDots from '../common/LoadingDots';

type AnySkillComponent = React.ComponentType<
  UiSkillProps<unknown, unknown> & { data: unknown }
>;

function SkillBlock({ frame }: { frame: SkillUiFrame }) {
  const dispatch = useDispatch<AppDispatch>();
  const [submitting, setSubmitting] = useState(false);
  const persisted = frame.submitted;
  const [done, setDone] = useState(() => Boolean(persisted));

  const handleSubmit = useCallback(
    async (payload: unknown) => {
      if (submitting) return;
      setSubmitting(true);
      try {
        const res = await dispatch(
          submitTrainSkillThunk({ skillName: frame.skill_name, payload }),
        ).unwrap();
        if (res.ok) setDone(true);
        else if (res.msg) dispatch(showToast({ message: res.msg, type: 'error' }));
      } finally {
        setSubmitting(false);
      }
    },
    [dispatch, submitting, frame.skill_name],
  );

  const key = frame.skill_name as keyof typeof UI_SKILL_REGISTRY;
  if (!(key in UI_SKILL_REGISTRY)) return null;
  const SkillComp = UI_SKILL_REGISTRY[key] as unknown as AnySkillComponent;

  return (
    <div className={`mt-3${submitting || done ? ' pointer-events-none' : ''}`}>
      <SkillComp
        data={frame.data as TrainMultiSegmentSkillData}
        onSubmit={handleSubmit}
        submitting={submitting}
        submitted={done}
        initialSelections={persisted?.selections}
      />
    </div>
  );
}

interface MessageItemProps {
  message: ChatMessage;
  isStreamingTarget: boolean;
}

function MessageItem({ message, isStreamingTarget }: MessageItemProps) {
  const contentElRef = useRef<HTMLDivElement | null>(null);
  const dispatch = useDispatch<AppDispatch>();
  const isUser = message.role === 'user';

  const handleViewPlan = useCallback(() => {
    if (message.planId) dispatch(fetchPlanThunk(message.planId));
  }, [dispatch, message.planId]);

  useEffect(() => {
    if (isStreamingTarget && contentElRef.current) {
      streamingTargets.set(message.id, contentElRef.current);
    }
    return () => {
      if (streamingTargets.get(message.id) === contentElRef.current) {
        streamingTargets.delete(message.id);
      }
    };
  }, [isStreamingTarget, message.id]);

  if (message.kind === 'loading') {
    return (
      <div className="animate-slide-in flex max-w-[800px] gap-4 will-change-transform">
        <div className="flex h-9 w-9 flex-shrink-0 items-center justify-center rounded-full bg-primary text-sm text-white">
          <i className="fa-solid fa-robot" />
        </div>
        <div className="relative rounded-xl border border-black/5 bg-white px-6 py-4 text-[15px] leading-[1.8] shadow-bubble">
          <LoadingDots />
        </div>
      </div>
    );
  }

  return (
    <div
      className={`animate-slide-in flex max-w-[800px] gap-4 will-change-transform ${
        isUser ? 'flex-row-reverse self-end' : ''
      }`}
    >
      {}
      <div
        className={`flex h-9 w-9 flex-shrink-0 items-center justify-center rounded-full text-sm text-white ${
          isUser ? 'bg-accent' : 'bg-primary'
        }`}
      >
        <i className={`fa-solid ${isUser ? 'fa-user' : 'fa-robot'}`} />
      </div>

      {}
      <div
        className={`relative rounded-xl px-6 py-4 text-[15px] leading-[1.8] shadow-bubble ${
          isUser
            ? 'rounded-tr-[2px] bg-primary text-white'
            : 'rounded-tl-[2px] border border-black/5 bg-white text-text-main before:absolute before:bottom-[15px] before:left-0 before:top-[15px] before:w-[3px] before:rounded-[0_2px_2px_0] before:bg-accent before:opacity-50 before:content-[""]'
        }`}
      >
        {}
        <div ref={contentElRef}>
          {}
          {isStreamingTarget ? null : (
            <span dangerouslySetInnerHTML={{ __html: escapeHtml(message.content) }} />
          )}
        </div>

        {}
        {isStreamingTarget && message.waiting && <LoadingDots />}

        {}
        {(message.planId || message.planPending) && (
          <button
            type="button"
            onClick={handleViewPlan}
            disabled={!message.planId}
            className={`mt-3 flex items-center gap-1.5 rounded-sm border px-3 py-1.5 text-[13px] font-semibold transition-colors duration-200 ${
              message.planId
                ? 'cursor-pointer border-accent bg-transparent text-accent hover:bg-accent hover:text-white'
                : 'cursor-progress border-accent/40 bg-accent/5 text-accent/70'
            }`}
          >
            {message.planId ? (
              <>
                <i className="fa-regular fa-map" /> 查看行程清单
              </>
            ) : (
              <>
                <i className="fa-solid fa-spinner fa-spin" /> 行程清单生成中，可先看正文
              </>
            )}
          </button>
        )}

        {}
        {message.skillUi && !isStreamingTarget && <SkillBlock frame={message.skillUi} />}
      </div>
    </div>
  );
}

export default memo(MessageItem);
