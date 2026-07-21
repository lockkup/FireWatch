import type { ReactNode } from "react";

import styles from "./SummaryCard.module.css";

export type SummaryCardAccent = "red" | "orange" | "blue" | "green";

interface SummaryCardProps {
  label: string;
  value: string;
  meta: string;
  icon: ReactNode;
  accent: SummaryCardAccent;
  variant?: "default" | "status";
}

export function SummaryCard({ label, value, meta, icon, accent, variant = "default" }: SummaryCardProps) {
  return (
    <article className={styles.card}>
      <div className={styles.head}>
        <div>
          <div className={styles.label}>{label}</div>
          <div className={variant === "status" ? styles.statusValue : styles.value}>{value}</div>
          <div className={styles.meta}>{meta}</div>
        </div>
        <div className={`${styles.icon} ${styles[accent]}`}>{icon}</div>
      </div>
    </article>
  );
}
