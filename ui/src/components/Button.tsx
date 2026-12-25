import { cva, type VariantProps } from "class-variance-authority";
import type { ComponentProps } from "react";
import { cn } from "../lib/cn";

const styles = cva(
  "inline-flex min-h-10 items-center justify-center gap-2 rounded-lg text-sm font-semibold transition-colors disabled:opacity-50",
  {
    variants: {
      variant: {
        solid: "bg-ink px-4 text-fog hover:bg-teal",
        outline: "border border-line bg-panel px-3 hover:border-teal hover:text-teal",
        icon: "size-10 text-muted hover:bg-panel hover:text-teal",
      },
    },
    defaultVariants: { variant: "outline" },
  },
);

type ButtonProps = ComponentProps<"button"> & VariantProps<typeof styles>;

export function Button({ className, variant, ...props }: ButtonProps) {
  return <button type="button" className={cn(styles({ variant }), className)} {...props} />;
}
