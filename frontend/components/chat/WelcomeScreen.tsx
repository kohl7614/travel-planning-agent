'use client';

import { memo } from 'react';
import TripForm from './TripForm';

function WelcomeScreen() {
  return (
    <div className="m-auto flex w-full justify-center py-2">
      <TripForm />
    </div>
  );
}

export default memo(WelcomeScreen);
