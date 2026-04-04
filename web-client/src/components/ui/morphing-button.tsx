import React from 'react';
import { motion, AnimatePresence } from 'motion/react';
import { Mic, Square } from 'lucide-react';

interface MorphingButtonProps {
  isRecording: boolean;
  onToggle: () => void;
  className?: string;
}

export const MorphingButton: React.FC<MorphingButtonProps> = ({
  isRecording,
  onToggle,
  className = '',
}) => {
  const springConfig = {
    type: 'spring',
    stiffness: 240,
    damping: 18,
    mass: 1.1,
  } as const;

  return (
    <div className={`flex w-full flex-col items-center justify-center transition-colors duration-500 ${className}`}>
      <div className={`flex items-center justify-center will-change-transform`}>
        <motion.div
          layout
          transition={springConfig}
          style={{ borderRadius: 32 }}
          className={`relative flex items-center overflow-hidden border transition-colors duration-300 shadow-lg ${
            isRecording
              ? 'bg-red-50 border-red-500/30 w-64'
              : 'bg-emerald-50 border-emerald-500/30 w-auto'
          }`}
        >
          <AnimatePresence mode="popLayout">
            {isRecording && (
              <motion.div
                key="recording-status"
                initial={{ opacity: 0, x: -10 }}
                animate={{ opacity: 1, x: 0 }}
                exit={{ opacity: 0 }}
                transition={{ ...springConfig }}
                className="flex flex-1 items-center px-4"
              >
                  <span className="w-full text-red-600 animate-pulse font-semibold text-sm">
                    ● Recording Live...
                  </span>
              </motion.div>
            )}
          </AnimatePresence>

          <motion.button
            layout
            onClick={onToggle}
            transition={springConfig}
            className={`relative flex items-center justify-center gap-3 rounded-full font-bold whitespace-nowrap transition-colors duration-300 ${
              isRecording
                ? 'bg-red-500 px-5 py-3 text-white shadow-sm hover:bg-red-600'
                : 'bg-emerald-500 px-6 py-4 text-white hover:bg-emerald-600 shadow-md'
            }`}
          >
            <AnimatePresence mode="popLayout" initial={false}>
              {!isRecording && (
                <motion.span
                  key="mic-icon"
                  layout
                  className="origin-right"
                  initial={{ opacity: 0, scale: 0, filter: 'blur(4px)' }}
                  animate={{ opacity: 1, scale: 1, filter: 'blur(0px)' }}
                  exit={{ opacity: 0, scale: 0, filter: 'blur(4px)' }}
                  transition={springConfig}
                >
                  <Mic className="h-5 w-5 text-white" />
                </motion.span>
              )}
            </AnimatePresence>

            <AnimatePresence mode="popLayout" initial={false}>
              {isRecording && (
                <motion.span
                  key="stop-icon"
                  layout
                  className="origin-right"
                  initial={{ opacity: 0, scale: 0, filter: 'blur(4px)' }}
                  animate={{ opacity: 1, scale: 1, filter: 'blur(0px)' }}
                  exit={{ opacity: 0, scale: 0, filter: 'blur(4px)' }}
                  transition={springConfig}
                >
                  <Square className="h-4 w-4 text-white" fill="currentColor" />
                </motion.span>
              )}
            </AnimatePresence>

            <motion.span layout="position" className="text-base tracking-tight">
              {isRecording ? "Stop" : "Capture Audio"}
            </motion.span>
          </motion.button>
        </motion.div>
      </div>
    </div>
  );
};
