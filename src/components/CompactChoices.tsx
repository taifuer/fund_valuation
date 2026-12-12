import { useState, type ReactNode } from 'react';
import styles from './AnalysisBase.module.css';

interface Props {
  label: string;
  className: string;
  count: number;
  children: ReactNode;
  compact?: boolean;
}

export default function CompactChoices({ label, className, count, children, compact = true }: Props) {
  const [expanded, setExpanded] = useState(false);
  const collapsible = count > 10 && compact;
  return (
    <div role="group" aria-label={label} className={`${className} ${collapsible && !expanded ? styles.compactChoices : ''}`}>
      {children}
      {collapsible && <button type="button" className={styles.disclosure}
        aria-expanded={expanded} onClick={() => setExpanded(value => !value)}>
        {expanded ? '收起' : `展开全部 (${count})`}
      </button>}
    </div>
  );
}
