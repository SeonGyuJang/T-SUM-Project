"use client";

import { Loader2, Search } from "lucide-react";
import { useId, useState, type FormEvent } from "react";
import { Button, ButtonLink } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { api, ApiError, type ResolveResult } from "@/lib/api";

const TIPS: { label: string; example: string }[] = [
  { label: "브랜드", example: "삼성, 쿠쿠, 락앤락" },
  { label: "모델명·품번", example: "A100, SM-S921N" },
  { label: "용량·수량", example: "500ml, 2kg, 30개입" },
  { label: "색상·사이즈", example: "화이트, 270mm, L" },
];

const norm = (s: string) => s.replace(/\s+/g, "").toLowerCase();

/**
 * 후보 중에 찾는 상품이 없을 때 더 자세한 상품명으로 다시 검색한다.
 * 다시 찾은 결과는 하나로 좁혀져도 바로 분석하지 않고 후보로 보여준다(select=true).
 */
export function RefineSearch({
  initialQuery,
  previousQueries,
  onResult,
  emphasized = false,
}: {
  initialQuery: string;
  /** 이미 검색한 상품명들: 같은 검색어를 그대로 다시 보내지 않도록 안내한다 */
  previousQueries: string[];
  onResult: (res: ResolveResult) => void;
  /** 후보가 하나도 없을 때처럼, 다시 검색이 주된 다음 행동일 때 */
  emphasized?: boolean;
}) {
  const [query, setQuery] = useState(initialQuery);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const ids = { input: useId(), help: useId(), err: useId(), title: useId() };

  const onSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (busy) return;
    const q = query.trim();
    if (norm(q).length < 2) return setError("상품명을 두 글자 이상 입력해 주세요.");
    if (previousQueries.some((p) => norm(p) === norm(q))) {
      return setError("이미 검색한 상품명이에요. 브랜드, 모델명, 용량 같은 정보를 더해 주세요.");
    }
    setBusy(true);
    setError(null);
    try {
      const res = await api.resolve({ query: q, select: true });
      if (res.candidates.length === 0) {
        setError(res.message || "이 상품명으로는 찾지 못했어요. 단어를 조금 바꾸거나 상품 링크로 분석해 보세요.");
      } else {
        onResult(res);
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "다시 검색하지 못했어요. 잠시 후 다시 시도해 주세요.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card className={emphasized ? "space-y-4 border-primary/40 p-5 md:p-6" : "space-y-4 p-5 md:p-6"}>
      <section aria-labelledby={ids.title} className="space-y-4">
        <div className="space-y-1">
          <h2 id={ids.title} className="text-h3">
            {emphasized ? "더 자세한 상품명으로 다시 찾아볼까요?" : "찾는 상품이 없나요?"}
          </h2>
          <p className="text-caption text-muted">상품명에 아래 정보를 더하면 원하는 상품을 찾기 쉬워요.</p>
        </div>
        <ul className="grid gap-2 sm:grid-cols-2" aria-label="검색어에 더하면 좋은 정보">
          {TIPS.map((t) => (
            <li key={t.label} className="rounded-lg bg-subtle px-3 py-2 text-caption">
              <span className="font-semibold">{t.label}</span>
              <span className="text-muted"> · 예: {t.example}</span>
            </li>
          ))}
        </ul>
        <form onSubmit={(e) => void onSubmit(e)} noValidate className="space-y-2">
          <label htmlFor={ids.input} className="text-caption font-medium">
            다시 검색할 상품명
          </label>
          <div className="flex flex-col gap-3 sm:flex-row">
            <input
              id={ids.input}
              type="search"
              autoComplete="off"
              value={query}
              onChange={(e) => {
                setQuery(e.target.value);
                if (error) setError(null);
              }}
              placeholder="예: 락앤락 보온 텀블러 500ml 화이트"
              aria-invalid={!!error}
              aria-describedby={`${ids.help}${error ? ` ${ids.err}` : ""}`}
              className="h-12 w-full rounded border border-border-strong bg-surface px-4 text-body text-text placeholder:text-muted/80 focus:border-primary focus:outline-none focus:ring-2 focus:ring-primary/20"
            />
            <Button type="submit" size="md" className="h-12 shrink-0" disabled={busy}>
              {busy ? <Loader2 aria-hidden className="size-5 animate-spin" /> : <Search aria-hidden className="size-5" />}
              {busy ? "찾는 중…" : "다시 찾기"}
            </Button>
          </div>
          <p id={ids.help} className="text-caption text-muted">
            다시 찾은 결과는 바로 분석하지 않고 후보로 보여 드려요.
          </p>
          <div aria-live="polite">
            {error && (
              <p id={ids.err} role="alert" className="text-caption font-medium text-danger">
                {error}
              </p>
            )}
          </div>
        </form>
        <p className="text-caption text-muted">
          그래도 없다면 쿠팡 상품 페이지의 링크를 붙여 넣는 방법이 가장 정확해요.{" "}
          <ButtonLink href="/analyze" variant="link" size="sm" className="h-auto">
            링크로 분석하기
          </ButtonLink>
        </p>
      </section>
    </Card>
  );
}
