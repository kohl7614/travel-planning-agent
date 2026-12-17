module.exports = {
  content: ['./app/**/*.{ts,tsx}', './components/**/*.{ts,tsx}', './lib/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        primary: {
          DEFAULT: '#1a4d54',
          light: '#2c6e7a',
        },
        accent: {
          DEFAULT: '#c28e5c',
          hover: '#a67545',
        },
        sand: '#f5f2eb',
        map: 'rgba(26, 77, 84, 0.08)',
        'text-main': '#2c3e50',
        'text-serif': '#1a4d54',
        'text-light': '#7f8c8d',
      },
      fontFamily: {
        sans: ['"Noto Sans SC"', 'ui-sans-serif', 'system-ui', 'sans-serif'],
        serif: ['"Noto Serif SC"', 'ui-serif', 'Georgia', 'serif'],
        display: ['"Playfair Display"', 'ui-serif', 'Georgia', 'serif'],
      },
      borderRadius: {
        sm: '8px',
        md: '16px',
        lg: '24px',
        xs: '4px',
      },
      boxShadow: {
        glass: '0 8px 32px 0 rgba(26, 77, 84, 0.08)',
        bubble: '0 2px 8px rgba(0, 0, 0, 0.05)',
        icon: '0 4px 12px rgba(26, 77, 84, 0.2)',
        toast: '0 10px 30px rgba(0, 0, 0, 0.2)',
      },
      backdropBlur: {
        card: '20px',
        overlay: '8px',
      },
      keyframes: {
        flyAcross: {
          '0%': { transform: 'translate(-100px, 0)' },
          '100%': { transform: 'translate(calc(100vw + 200px), -100px)' },
        },
        slideIn: {
          from: { opacity: '0', transform: 'translateY(10px)' },
          to: { opacity: '1', transform: 'translateY(0)' },
        },
        waveFloat: {
          '0%, 100%': { transform: 'translateY(2px)', opacity: '0.35' },
          '50%': { transform: 'translateY(-4px)', opacity: '1' },
        },
      },
      animation: {
        'fly-across': 'flyAcross 60s linear infinite',
        'slide-in': 'slideIn 0.3s ease',
        'wave-float': 'waveFloat 0.9s infinite ease-in-out',
      },
      screens: {
        narrow: { max: '900px' },
      },
    },
  },
  plugins: [],
};
