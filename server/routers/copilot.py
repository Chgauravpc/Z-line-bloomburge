from anthropic import Anthropic, beta_tool
from fastapi import APIRouter
from pydantic import BaseModel

import os
from server.cache import cache
#the same cache the quote loops fill 

router = APIRouter()
# a mini-app, same pattern as other routers. 

client = Anthropic()
# reads anthropic_api_key from the environment automatically

class AskBody(BaseModel):
  question: str

@beta_tool 
#This decorator turns a plain functon into a tool 
def get_quote(ticker: str) -> str:
   #Something claude is allowed to call while answering
   """ Get the live cached quote for a ticker symbol, e.g. AAPL"""
   # `or {}`: the quotes sweep may not have run yet, and cache.get returns None on a cold
   # cache -- .get() on that raises AttributeError inside the tool loop.
   quotes = cache.get("quotes") or {}
   return str(quotes.get(ticker.upper(), "no data for this ticker"))

@beta_tool
def get_macro() -> str:
   """ Get the current macro backdrop: 10Y and 2Y Treasury yields, VIX, and the dollar index.
   Call this for any question about rates, volatility, the dollar, or overall market conditions."""
   # beta_tool builds the tool's description from this docstring, and the description is what
   # Claude reads to decide whether to call the tool. Without one the description ships empty.
   out = {}
   for key in ("yield:10Y", "yield:2Y", "vix", "dxy"):
      out[key] = cache.get(key)
   return str(out)

@router.post("/api/copilot")
def ask(body: AskBody):
   if not os.environ.get("ANTHROPIC_API_KEY"):
      return {"answer": "COPILOT OFFLINE: no API key configured yet. Set ANTHROPIC_API_KEY and restart the server."}
   
   runner = client.beta.messages.tool_runner(
      #runs the agent loop for you:
      model = "claude-opus-4-8",
      #ask -> claude requests a tool -> your function
      max_tokens = 16000,
      #runs -> result goes back -> Claude answers.
      thinking = {"type": "adaptive"},

      #lets claude reason harder on hard questions

      tools = [get_quote, get_macro], 
      system = (
         "You are Z-Line Copilot, the AI analyst inside the ZLCG market terminal. "
         "Use the tools for any live market data -- never guess numbers. "
         "Be terse and precise, like a Bloomberg function."
      ),
      messages = [{"role" : "user", "content" : body.question}], 
   )

   final = runner.until_done()
   #blocks until the loop finishes 
   text = "".join(b.text for b in final.content if b.type == "text")
   return {"answer" : text} 

# FastAPI turns this dictionary into JSON. 
   
