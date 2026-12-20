// The AudioContext supplies mono samples at 16 kHz. Leave the output silent.
class Capture extends AudioWorkletProcessor {
  constructor(){
    super();
    this.samples=new Int16Array(512);
    this.offset=0;
  }
  process(inputs){
    const input=inputs[0][0];
    if(input) for(const value of input){
      this.samples[this.offset++]=Math.max(-32768,Math.min(32767,Math.round(value*32768)));
      if(this.offset===this.samples.length){
        this.port.postMessage(this.samples.buffer);
        this.offset=0;
      }
    }
    return true;
  }
}
registerProcessor("third-mic",Capture);
