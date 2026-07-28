import { Component, type ReactNode } from "react";
import { PanelError } from "./panel-state";
import { reportLovableError } from "@/lib/lovable-error-reporting";

/**
 * AppShell renders TopNav (ticker tape, tab bar, the quote websocket) as a SIBLING of the
 * per-page content, not an ancestor -- so without this, a throw anywhere in a page's content
 * unwinds past TopNav too, and the only boundary left is __root's, which blanks the entire app
 * and kills the feed along with it. This keeps a content crash scoped to the content.
 */
type State = { error: Error | null };

export class ContentErrorBoundary extends Component<{ children: ReactNode }, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error) {
    console.error(error);
    reportLovableError(error, { boundary: "content_error_boundary" });
  }

  render() {
    if (this.state.error) {
      return (
        <PanelError
          error={this.state.error}
          onRetry={() => this.setState({ error: null })}
        />
      );
    }
    return this.props.children;
  }
}
