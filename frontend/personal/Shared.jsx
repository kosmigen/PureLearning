import { useId, useState } from 'react';
import * as Tabs from '@radix-ui/react-tabs';
import * as Dialog from '@radix-ui/react-dialog';
import { motion } from 'motion/react';

export function Picture({ item, eager = false }) {
  const [failed, setFailed] = useState(false);
  return item.image && !failed
    ? <img src={item.image} srcSet={item.srcSet || undefined} sizes={item.sizes} alt=""
        decoding="async" loading={eager ? 'eager' : 'lazy'} onError={() => setFailed(true)} />
    : <span className="kc-lettering">{item.title}</span>;
}

export function Switcher({ label, options, value, onChange, aside = null, children }) {
  const id = useId();
  return <Tabs.Root value={value} onValueChange={onChange}>
    <div className="kc-bar">
      <Tabs.List className="kc-tabs" aria-label={label}>
        {options.map(option => <Tabs.Trigger key={option} value={option}>
          {option}
          {value === option && <motion.span className="kc-line" layoutId={id} transition={{ duration: .24 }} />}
        </Tabs.Trigger>)}
      </Tabs.List>
      {aside}
    </div>
    {options.map(option => <Tabs.Content key={option} value={option}>
      {value === option && children}
    </Tabs.Content>)}
  </Tabs.Root>;
}

export function Modal({ children, trigger, label, className = '' }) {
  return <Dialog.Root>
    <Dialog.Trigger type="button" aria-label={label} className={className}>{trigger}</Dialog.Trigger>
    <Dialog.Portal>
      <Dialog.Overlay className="kc-overlay" />
      <Dialog.Content className="kc-modal" aria-describedby={undefined}>
        <Dialog.Close className="kc-close" aria-label="关闭">
          <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" stroke="currentColor" strokeLinecap="round" strokeWidth="1.6">
            <path d="M6 6l12 12M6 18L18 6"/>
          </svg>
        </Dialog.Close>
        {children}
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>;
}
