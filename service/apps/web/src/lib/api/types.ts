import type { AnalysisView, CreateAnalysisResponse, DetectResult, ProductSummary, ResolveResult, ReviewPage } from "./schema";

/** select=true: 후보 화면에서 다시 검색할 때. 결과가 하나뿐이어도 자동으로 분석하지 않고 후보로 보여준다. */
export type ResolveInput = { url: string } | { query: string; select?: boolean } | { image: File };

export type ReviewQuery = { star?: number | null; offset?: number; limit?: number; modelVersion?: string | null };

export interface RealstarApi {
  resolve(input: ResolveInput): Promise<ResolveResult>;
  createAnalysis(productId: string, opts?: { forceRefresh?: boolean; redetect?: boolean; source?: Record<string, unknown> }): Promise<CreateAnalysisResponse>;
  getAnalysis(id: string): Promise<AnalysisView>;
  /** 수집을 마친 상품 목록 (수집기 output/ + 분석 기록) */
  listProducts(): Promise<ProductSummary[]>;
  /** 수집한 리뷰 원문 (별점 필터·페이지) */
  getReviews(productId: string, q?: ReviewQuery): Promise<ReviewPage>;
  /** 사용자가 입력한 리뷰 글을 바로 판별 (서버에 저장하지 않음) */
  detectReviews(texts: string[]): Promise<DetectResult>;
}
