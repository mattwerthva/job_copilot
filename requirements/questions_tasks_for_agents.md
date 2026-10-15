
## Lets brainstorm some questions, tasks, bigger picture goals to asks or give agents

- what are the Opps that I should send follow up email (no activity in 1-2 weeks).  Looks like a DB call.  Maybe a tool that does DB call to inform Agent.  Added trickiness because "direct apply" roles dont have a recruiter contact or email.
- What are the JDs that really match my goals?  Maybe tool to retrieve JD, not every Note
- Note, given the new push of recent "direct apply" I mark this as Applying so I can distinsguish human contact with Applied

- How do I prep for this next interview - needs get_opportunity with all notes
- Summarize the status/history of thie Opp any time something noteable changes.  History, next steps, what to prepare for.
- Maybe a Tool to get_all_opp_status-summaries with filters for applying, applied, interviewing
- maybe inguest emails and associate with Opps?  Maybe add email records?
- build ongoing list of AI skills I need to focus on given the roles
- maybe taylor a custom resume to match a JD.  Input JD url or Note + google drive connector to write a customzed resume and/or cover letter.

- how can we get an agent to search for new matching JDs?  Then recommend apply to these, then apply.  There are tools for this, but I dont like them

- we need something useful that can utilize multi step decisions and autonomous always working

### Claude ideas:
- Worked through in [`agent_goals_and_tools.md`](./agent_goals_and_tools.md):
  goals sorted by shape (query / workflow / agent), a tiered tool set, the
  missing "suggestions" write target, and a roadmap tweak (LangGraph pass after
  E3b, not gated on Phase D).