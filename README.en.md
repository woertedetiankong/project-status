# project-status

[中文](README.md)

One local page for a project that several AI agents work on. It puts Claude Code, Codex and Antigravity together and shows where the project is, who is working, and **what waits for you to decide**. When something is finished, a second page says in plain words **what it changed**.

It is made for people who direct agents and may not read code. The page follows your browser's language, English or Chinese. The pictures show a made-up flower shop.

![The home page: the project on top, who is working below](docs/home.png)

## Install

Python 3.9 or later, nothing else.

```bash
git clone https://github.com/woertedetiankong/project-status
cd project-status
python3 install.py            # into every one of Claude Code, Codex and Antigravity found here; also updates (use python on Windows)
python3 install.py --remove   # takes it out again
```

Then say to any of them, in your project:

- "**Show the project status**" opens the page.
- "**Which project needs me?**" opens one page with all your projects, those with something waiting first.
- "**Show me this change**" writes a page about one change. You can name it: "show me yesterday's change to the login".

## The home page

- **The project**: where it is, what it can do, how far your requests are, what was decided. An AI reads the project and writes this. It has to say how it knows that something works, words given as yours must be in your conversations, and features changed since then are marked.
- **Who is working**: a row for each requirement, a stroke for each stretch of an agent's work. Yellow means one thing: it waits for you, or it halted and may need you. Pale yellow has waited for longer, grey was answered. After a quiet day the chart looks further back by itself. This part moves to the top while agents are working.
- Click a yellow card for the agent's own words, pictures, and where to answer. Its options, the files it names and the command to go back are copied with a click. "What changed" lists every page about a change. Drag the strip at the bottom to look back.
- With more than one project, "All projects" at the top left puts what waits in each of them on one page; click one to open that card in its project. Only projects whose status was opened are there. A project inside another is listed by itself and not counted twice.

## The page about a change

![A change: before and after, what was touched, what to watch](docs/change.png)

- **Before and after**, with pictures where there is something to see.
- **What was touched**: changed, not changed but affected, not affected.
- **What to watch** and **going back**, each marked as tested, tested with made-up data only, or not checked. To go back there is a sentence to copy for your AI.
- **Code** opens the files, lines and differences.

The files, line counts, touched parts and quoted code come from git, not from the AI. The page is refused if a changed file is missing from it, or if something is called tested without saying how. What to watch and what is affected is still the AI's judgement, and it can miss things. The program cannot tell whether the AI really ran a test it describes.

This needs git. The AI reads code and runs the project in copies, so it takes longer and uses more of your quota.

## What it does and does not do

- The local program only reads the conversation records on this computer and the project's git. It writes nothing to your project. Notes, pages and test copies are in `~/.project-status`. Key files such as `.env` and `*.pem` are taken out of the copies; keys written in ordinary code are not recognised. For a project whose records take more than a second to read, what was read of the conversations is kept there too, so that it opens faster; once a conversation is deleted, that copy is dropped the next time it is used, and copies unused for 30 days are cleared.
- The page can only be opened on this computer, and the program uploads nothing. It stops after three hours with no page open.
- The program uses no AI. Writing up the project, grouping work and wording questions is done by the AI you ask, on that AI's quota. That AI then reads your messages and the ends of conversations, including those with the other two.
- You cannot answer from the page. Go back to the conversation.

## Known limits

- Used for real on macOS only. The automatic tests run on macOS, Linux and Windows.
- The whole flow has been tried in Claude Code only. The records of Codex and Antigravity are read, but the skill has not been run inside them yet.
- A Claude Code conversation opened in a folder above the project counts only if at least a quarter of it took place inside the project, and not if it has been untouched for 120 days.
- None of the three tools documents its record format, so an update can break reading. The page says which tool is missing; the others go on.
- Some of "waits for you" is read from an agent's last few lines, and can be wrong. "Not needed any more" takes a card away, and can be undone right after.
- An agent that went quiet before it was done is listed under "for you to decide", for three days. Whether it waits for a permission or its window was closed is a guess: in Claude Code the page says "may need your permission" when something it wants to do has not started after 3 minutes; for sub-agents, Codex and Antigravity after 15.

## Tests

```bash
python3 -m unittest discover -s tests
```

## License

[MIT](LICENSE)
