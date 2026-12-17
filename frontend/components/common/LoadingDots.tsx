'use client';

import { memo } from 'react';

const WAVE_DELAYS = ['-0.72s', '-0.54s', '-0.36s', '-0.18s', '0s'];

function LoadingDots() {
  return (
    <div className="flex h-4 items-center gap-1.5 px-1">
      {WAVE_DELAYS.map((delay, index) => (
        <span
          key={index}
          className="h-1.5 w-1.5 animate-wave-float rounded-full bg-primary"
          style={{ animationDelay: delay }}
        />
      ))}
    </div>
  );
}

export default memo(LoadingDots);