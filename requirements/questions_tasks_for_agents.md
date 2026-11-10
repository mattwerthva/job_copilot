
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

- It seems like we might need an intergration with my calendar to see upcoming meetings and interviews.  That will help with prepare me for this interview.
- another Tool is which Opps need a follow up email?  It might be time to look into email and calendar integrations and then agent tools to sync records against opportunities.  This might unlock a lot of useful things Agents can work on.
  - sync / pull in latest emails and invites related to Opp.  Add records to DB tied to Opp
  - allow Agents to review past emails and meetings, and have visability of upcoming meetings
- when adding new JD or Opp, cross check against required skills gap and add new items to gap list.  Maybe gap list should keep score of how often it comes up

- Agent task, go back and look at roles not-selected and maybe no-response and see if the role is still open or if there are new roles at the company.  Contoso and Helix Systems still have the role active and new roles posted.  I guess the agent could suggues follow up and draft an email.

- track a list of company websites to monitor for new relivant roles

### Claude ideas:
- Worked through in [`agent_goals_and_tools.md`](./agent_goals_and_tools.md):
  goals sorted by shape (query / workflow / agent), a tiered tool set, the
  missing "suggestions" write target, and a roadmap tweak (LangGraph pass after
  E3b, not gated on Phase D).