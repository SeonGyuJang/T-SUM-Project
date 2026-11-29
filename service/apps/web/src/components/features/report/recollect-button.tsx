"use client";

import { RefreshCw, ScanSearch } from "lucide-react";
import { Button } from "@/components/ui/button";
import { useStartAnalysis } from "@/lib/use-start-analysis";

/** 저장된 파일·캐시를 쓰지 않고 수집기를 다시 실행한다(force_refresh). */
export function RecollectButton({ productId, url }: { productId: string; url?: string | null }) {
  const { state, error, start } = useStartAnalysis();
  return (
    <span className="inline-flex flex-col items-start gap-1">
      <Button
        variant="secondary"
        size="sm"
        disabled={state.busy}
        onClick={() => void start(productId, { type: "refresh", url: url ?? undefined }, { forceRefresh: true })}
      >
        <RefreshCw aria-hidden className={state.busy ? "size-4 animate-spin" : "size-4"} />
        최신 리뷰로 다시 수집
      </Button>
      {error && <span role="alert" className="text-caption text-danger">{error}</span>}
    </span>
  );
}

/**
 * 리뷰를 다시 모으지 않고, 이미 저장된 리뷰를 지금 모델로 다시 판별한다(redetect).
 * 쿠팡에 접속하지 않으므로 차단 대기 중에도 쓸 수 있다.
 */
export function RedetectButton({
  productId,
  url,
  size = "sm",
  variant = "secondary",
}: {
  productId: string;
  url?: string | null;
  size?: "sm" | "md";
  variant?: "secondary" | "ghost";
}) {
  const { state, error, start } = useStartAnalysis();
  return (
    <span className="inline-flex flex-col items-start gap-1">
      <Button
        variant={variant}
        size={size}
        disabled={state.busy}
        title="리뷰를 다시 모으지 않고, 저장된 리뷰를 지금 모델로 다시 판별해요"
        onClick={() => void start(productId, { type: "redetect", url: url ?? undefined }, { redetect: true })}
      >
        <ScanSearch aria-hidden className={state.busy ? "size-4 animate-pulse" : "size-4"} />
        AI 리뷰 다시 판별
      </Button>
      {error && <span role="alert" className="text-caption text-danger">{error}</span>}
    </span>
  );
}
