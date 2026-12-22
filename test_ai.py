import os, sys
os.environ["TOPIC"] = "कुलधरा: राजस्थान का वीरान गाँव"
import ai
import documentary_bot as bot

real = ai.ask_json
for name, fn in (("Gemini", lambda p: ai.gemini(p, ai.gemini_keys())),
                 ("Groq", lambda p: ai.groq(p, os.environ["GROQ_API_KEY"])),
                 ("OpenRouter", lambda p: ai.openrouter(p, os.environ["OPENROUTER_API_KEY"]))):
    ai.ask_json = fn
    try:
        d = bot.make_script(os.environ["TOPIC"])
        print("RESULT", name, "OK scenes=%d words=%d" % (len(d["scenes"]), sum(len(s["narration"].split()) for s in d["scenes"])))
    except Exception as e:
        print("RESULT", name, "FAIL", str(e)[:250])
print("RESULT keys gemini=%d" % len(ai.gemini_keys()))
