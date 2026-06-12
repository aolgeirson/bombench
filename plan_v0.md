# Abstract
I want to create a benchmark harness for AI agents using the game "Keep Talking And Nobody Explodes".
The purpose of this is in order to assess communication capabilities, problem solving, general reasoning, and computer use in agents.
The exact details of the implementation are still up in the air.

# Architecture 
The application should be comprised of two agents and two harness.
They should have a shared communication channel but private scratchpads (although this can be achieved by simply not sharing reasoning chains).

## The Defuser
The defuser will play the game and control the bomb itself. 
Their harness is the most in-depth and needs the most work. 
The overall flow of action for them is as follows:
1. (if present) Read the Expert's message
2. Observe the scenario 
3. Interact with the game
4. Observe the results and decide to:
  a. Keep trying things on their end (go to step 2)
  b. Relay the information to the Expert (continue)
5. Write a message to be sent to the Expert and await for a reply. 

I don't know the best way to create the harness itself w.r.t observing and interacting with the game, however.

Note that the onus for ending the session lies with the defuser.

## The Expert
The expert serves as a bridge between the defuser and the manual, which is a pdf.
Their loop is much simpler and comprises of the following:
1. Read the defuser's message 
2. Based on the context, manual, and defuser's message, craft a message for the defuser
3. Send the message and await for a reply
