

Features needed:

- [x] display "{company_name} - {primary contact}" in pipeline and sync drop down
- [x] sync isnt finding Notes
- [x] sync should update existing
- [x] sync should bring in the folder
- [x] sync should bring in transcript
- [ ] handle long URLs in UI
- [x] sync import formatting.  should we handle markdown?  What does api offer?
      → API offers `summary_markdown` (structured) and `summary_text` (same content,
        markup stripped). We store markdown and render it. No raw typed notes exist.
- [ ] make other pipeline grid cell editable
- [ ] make UI a little more stylish and less black and white
