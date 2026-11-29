import katex from "katex";
import "katex/dist/katex.min.css";
import { cn } from "@/lib/cn";

/**
 * TeX 수식을 서버에서 KaTeX로 그린다(브라우저에서 스크립트를 돌리지 않음).
 * 화면 낭독기는 함께 생성되는 MathML을 읽는다.
 */
export function TeX({ tex, display = false, className }: { tex: string; display?: boolean; className?: string }) {
  const html = katex.renderToString(tex, {
    displayMode: display,
    throwOnError: false,
    output: "htmlAndMathml",
    strict: "ignore", // \text{} 안의 한글 허용
  });
  const Tag = display ? "div" : "span";
  return (
    <Tag
      className={cn(display && "overflow-x-auto overflow-y-hidden py-1", className)}
      // KaTeX가 만든 마크업. 입력은 이 저장소에 고정된 수식뿐이다
      dangerouslySetInnerHTML={{ __html: html }}
    />
  );
}
